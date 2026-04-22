"""Impact prediction.

Before applying any patch, the predictor asks the adapter what *would*
change — which packages, whether a reboot is needed, how many bytes to
download — and folds it into a RiskLevel so operators can review first.

Risk heuristic (coarse but useful):
    HIGH:   reboot required, any kernel/libc/systemd update, or >50 pkgs
    MEDIUM: any security update, 10..50 pkgs, or critical-service owner
    LOW:    everything else
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Sequence

from patching.adapters.base import PatchAdapter, UpdateCandidate
from patching.platform_info import PlatformInfo
from patching.runbook import Runbook, Step


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# Packages whose upgrade typically disrupts the running system.
_CRITICAL_PACKAGES: frozenset[str] = frozenset(
    {
        # Linux
        "linux", "linux-image", "linux-generic", "linux-headers",
        "kernel", "kernel-core", "kernel-modules",
        "glibc", "libc6", "libc",
        "systemd", "systemd-sysv",
        "openssl", "openssh-server", "openssh",
        "docker", "docker-ce", "containerd",
        # macOS
        "com.apple.pkg.update.os", "macOS",
        # Windows (Servicing-stack / cumulative update KBs often begin with 5)
    }
)


@dataclass(frozen=True)
class ImpactReport:
    runbook: str
    platform: str
    package_manager: str
    steps: tuple["StepImpact", ...]
    risk: RiskLevel
    reboot_required: bool
    total_packages: int
    total_download_bytes: int

    def format(self) -> str:
        lines = [
            f"Runbook: {self.runbook}",
            f"Platform: {self.platform} ({self.package_manager})",
            f"Risk: {self.risk.value.upper()}",
            f"Reboot required: {'yes' if self.reboot_required else 'no'}",
            f"Packages affected: {self.total_packages}",
            f"Estimated download: {_human_bytes(self.total_download_bytes)}",
            "",
            "Per-step breakdown:",
        ]
        for s in self.steps:
            lines.append(
                f"  - [{s.risk.value}] {s.step_name} ({s.step_type}): "
                f"{len(s.candidates)} pkg(s)"
                + (" [reboot]" if s.requires_reboot else "")
                + (" [security]" if s.has_security else "")
            )
            for c in s.candidates[:10]:
                lines.append(
                    f"      {c.name}: {c.current_version} -> {c.target_version}"
                )
            if len(s.candidates) > 10:
                lines.append(f"      ... and {len(s.candidates) - 10} more")
        return "\n".join(lines)


@dataclass(frozen=True)
class StepImpact:
    step_name: str
    step_type: str
    candidates: tuple[UpdateCandidate, ...]
    requires_reboot: bool
    has_security: bool
    risk: RiskLevel


class ImpactPredictor:
    def __init__(self, adapter: PatchAdapter, platform: PlatformInfo) -> None:
        self.adapter = adapter
        self.platform = platform

    def predict(self, runbook: Runbook) -> ImpactReport:
        step_impacts: list[StepImpact] = []
        total_bytes = 0
        total_pkgs = 0
        any_reboot = False

        for step in runbook.steps_for(self.platform.os):
            impact = self._predict_step(step)
            step_impacts.append(impact)
            total_pkgs += len(impact.candidates)
            total_bytes += sum(c.size_bytes or 0 for c in impact.candidates)
            any_reboot = any_reboot or impact.requires_reboot

        overall = _aggregate_risk(step_impacts, total_pkgs, any_reboot)
        return ImpactReport(
            runbook=runbook.name,
            platform=self.platform.os,
            package_manager=self.platform.package_manager,
            steps=tuple(step_impacts),
            risk=overall,
            reboot_required=any_reboot,
            total_packages=total_pkgs,
            total_download_bytes=total_bytes,
        )

    def _predict_step(self, step: Step) -> StepImpact:
        candidates: tuple[UpdateCandidate, ...] = ()
        reboot = False
        security = False

        if step.type == "update":
            found = self.adapter.list_updates(step.packages)
            # Filter strictly — `list_updates` may return extras on some PMs.
            wanted = set(step.packages)
            candidates = tuple(c for c in found if c.name in wanted or not wanted)
            reboot = any(c.requires_reboot for c in candidates) or any(
                _is_critical(c.name) for c in candidates
            )
            security = any(c.security for c in candidates)
        elif step.type == "wait_for_reboot":
            reboot = True

        risk = _step_risk(step, candidates, reboot, security)
        return StepImpact(
            step_name=step.name,
            step_type=step.type,
            candidates=candidates,
            requires_reboot=reboot,
            has_security=security,
            risk=risk,
        )


# ---- helpers ---------------------------------------------------------------


def _is_critical(pkg_name: str) -> bool:
    name = pkg_name.lower()
    if name in _CRITICAL_PACKAGES:
        return True
    # Any linux-image-* / kernel-* / linux-headers-*
    return (
        name.startswith("linux-image")
        or name.startswith("linux-headers")
        or name.startswith("kernel-")
    )


def _step_risk(
    step: Step,
    candidates: Sequence[UpdateCandidate],
    requires_reboot: bool,
    has_security: bool,
) -> RiskLevel:
    if requires_reboot or any(_is_critical(c.name) for c in candidates):
        return RiskLevel.HIGH
    if len(candidates) > 50:
        return RiskLevel.HIGH
    if has_security or len(candidates) >= 10:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def _aggregate_risk(
    steps: Sequence[StepImpact], total_pkgs: int, any_reboot: bool
) -> RiskLevel:
    if any_reboot or total_pkgs > 50 or any(s.risk == RiskLevel.HIGH for s in steps):
        return RiskLevel.HIGH
    if any(s.risk == RiskLevel.MEDIUM for s in steps) or total_pkgs >= 10:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def _human_bytes(n: int) -> str:
    if n <= 0:
        return "unknown"
    size = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"
