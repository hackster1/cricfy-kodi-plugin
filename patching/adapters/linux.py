"""Linux package-manager adapters.

Each adapter is a thin shell over its native CLI. Parsing is deliberately
defensive: package managers tweak their output across versions, so we
ignore lines we cannot parse rather than raising.
"""

from __future__ import annotations

import os
import re
from typing import Sequence

from patching.adapters.base import (
    CommandResult,
    Package,
    PatchAdapter,
    UpdateCandidate,
)


REBOOT_MARKER = "/var/run/reboot-required"


class _LinuxAdapterMixin:
    def reboot_required(self) -> bool:  # type: ignore[override]
        return os.path.exists(REBOOT_MARKER)


class AptAdapter(_LinuxAdapterMixin, PatchAdapter):
    name = "apt"

    def list_installed(self) -> list[Package]:
        res = self.run(["dpkg-query", "-W", "-f=${Package}\t${Version}\n"])
        packages: list[Package] = []
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 2 and parts[0]:
                packages.append(Package(parts[0], parts[1]))
        return packages

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        # `apt list --upgradable` is stable and machine-readable enough.
        self.run(["apt-get", "update", "-qq"])
        res = self.run(["apt", "list", "--upgradable"])
        candidates: list[UpdateCandidate] = []
        want = set(packages or [])
        pattern = re.compile(
            r"^(?P<name>[^/]+)/\S+\s+(?P<target>\S+)\s+\S+\s+\[upgradable from:\s+(?P<current>[^\]]+)\]"
        )
        for line in res.stdout.splitlines():
            m = pattern.match(line.strip())
            if not m:
                continue
            name = m.group("name")
            if want and name not in want:
                continue
            candidates.append(
                UpdateCandidate(
                    name=name,
                    current_version=m.group("current"),
                    target_version=m.group("target"),
                    security="-security" in line,
                )
            )
        return candidates

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        args = ["apt-get", "install", "-y", "--only-upgrade"]
        if dry_run:
            args.append("--dry-run")
        args.extend(packages)
        return self.run(args, timeout=1800)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        specs = [f"{name}={version}" for name, version in targets]
        return self.run(
            [
                "apt-get",
                "install",
                "-y",
                "--allow-downgrades",
                *specs,
            ],
            timeout=1800,
        )

    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:
        return self.run(["dpkg", "-V", *packages])


class _RpmAdapterMixin(_LinuxAdapterMixin):
    def list_installed(self) -> list[Package]:  # type: ignore[override]
        res = self.run(
            ["rpm", "-qa", "--queryformat", "%{NAME}\t%{VERSION}-%{RELEASE}\n"]
        )
        packages: list[Package] = []
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 2 and parts[0]:
                packages.append(Package(parts[0], parts[1]))
        return packages

    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:  # type: ignore[override]
        return self.run(["rpm", "-V", *packages])


class DnfAdapter(_RpmAdapterMixin, PatchAdapter):
    name = "dnf"

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        res = self.run(["dnf", "-q", "check-update"])
        # dnf exits 100 when updates are available — not an error here.
        candidates: list[UpdateCandidate] = []
        want = set(packages or [])
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) != 3:
                continue
            pkg_arch, target, _repo = parts
            name = pkg_arch.rsplit(".", 1)[0]
            if want and name not in want:
                continue
            candidates.append(
                UpdateCandidate(
                    name=name,
                    current_version="installed",
                    target_version=target,
                    security=False,
                )
            )
        # Mark security-flagged updates
        sec = self.run(["dnf", "-q", "updateinfo", "list", "security"])
        security_names = {
            line.split()[-1].rsplit(".", 1)[0].rsplit("-", 2)[0]
            for line in sec.stdout.splitlines()
            if line.strip()
        }
        return [
            UpdateCandidate(
                name=c.name,
                current_version=c.current_version,
                target_version=c.target_version,
                security=c.name in security_names,
            )
            for c in candidates
        ]

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        if dry_run:
            return self.run(["dnf", "-q", "check-update", *packages])
        return self.run(["dnf", "-y", "upgrade", *packages], timeout=1800)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        specs = [f"{name}-{version}" for name, version in targets]
        return self.run(["dnf", "-y", "downgrade", *specs], timeout=1800)


class YumAdapter(DnfAdapter):
    """yum is close enough to dnf for our subset."""

    name = "yum"

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        if dry_run:
            return self.run(["yum", "-q", "check-update", *packages])
        return self.run(["yum", "-y", "update", *packages], timeout=1800)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        specs = [f"{name}-{version}" for name, version in targets]
        return self.run(["yum", "-y", "downgrade", *specs], timeout=1800)


class ZypperAdapter(_RpmAdapterMixin, PatchAdapter):
    name = "zypper"

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        res = self.run(["zypper", "--quiet", "list-updates"])
        candidates: list[UpdateCandidate] = []
        want = set(packages or [])
        for line in res.stdout.splitlines():
            if not line.startswith("v |"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 6:
                continue
            name, current, target = parts[2], parts[3], parts[4]
            if want and name not in want:
                continue
            candidates.append(
                UpdateCandidate(
                    name=name, current_version=current, target_version=target
                )
            )
        return candidates

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        args = ["zypper", "--non-interactive", "update"]
        if dry_run:
            args.append("--dry-run")
        args.extend(packages)
        return self.run(args, timeout=1800)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        specs = [f"{name}={version}" for name, version in targets]
        return self.run(
            ["zypper", "--non-interactive", "install", "--oldpackage", *specs],
            timeout=1800,
        )


class PacmanAdapter(_LinuxAdapterMixin, PatchAdapter):
    name = "pacman"

    def list_installed(self) -> list[Package]:
        res = self.run(["pacman", "-Q"])
        packages: list[Package] = []
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) == 2:
                packages.append(Package(parts[0], parts[1]))
        return packages

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        self.run(["pacman", "-Sy"])
        res = self.run(["pacman", "-Qu"])
        candidates: list[UpdateCandidate] = []
        want = set(packages or [])
        # Output:  name current -> target
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) != 4 or parts[2] != "->":
                continue
            name, current, _, target = parts
            if want and name not in want:
                continue
            candidates.append(
                UpdateCandidate(
                    name=name, current_version=current, target_version=target
                )
            )
        return candidates

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        if dry_run:
            # pacman has no true dry-run for install; --print is close.
            return self.run(["pacman", "-Sp", "--noconfirm", *packages])
        return self.run(["pacman", "-S", "--noconfirm", *packages], timeout=1800)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        # pacman downgrades require the .pkg.tar.zst file or a cached version.
        specs = [f"{name}={version}" for name, version in targets]
        return self.run(
            ["pacman", "-U", "--noconfirm", "--needed", *specs], timeout=1800
        )

    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:
        return self.run(["pacman", "-Qkk", *packages])
