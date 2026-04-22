"""Abstract interface every package-manager adapter implements."""

from __future__ import annotations

import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Sequence


@dataclass(frozen=True)
class Package:
    """An installed package at a point in time (used for snapshots)."""

    name: str
    version: str


@dataclass(frozen=True)
class UpdateCandidate:
    """An available update returned by list_updates()."""

    name: str
    current_version: str
    target_version: str
    requires_reboot: bool = False
    size_bytes: int | None = None
    security: bool = False


@dataclass
class CommandResult:
    args: Sequence[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class PatchAdapter(ABC):
    """Thin abstraction over a concrete package manager.

    Concrete subclasses shell out to their tool. All methods return plain
    dataclasses so the orchestration layer stays platform-agnostic.
    """

    name: str = "abstract"
    requires_elevation: bool = True

    def __init__(self, runner=subprocess.run) -> None:
        self._runner = runner

    def run(self, args: Sequence[str], check: bool = False, timeout: int = 600) -> CommandResult:
        proc = self._runner(
            list(args),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        result = CommandResult(
            args=tuple(args),
            returncode=proc.returncode,
            stdout=getattr(proc, "stdout", "") or "",
            stderr=getattr(proc, "stderr", "") or "",
        )
        if check and not result.ok:
            raise RuntimeError(
                f"{' '.join(args)} exited {result.returncode}: {result.stderr.strip()}"
            )
        return result

    @abstractmethod
    def list_installed(self) -> list[Package]:
        """Return every installed package with its version."""

    @abstractmethod
    def list_updates(self, packages: Sequence[str] | None = None) -> list[UpdateCandidate]:
        """Return available updates. If `packages` is given, restrict to those."""

    @abstractmethod
    def apply_updates(self, packages: Sequence[str], dry_run: bool = False) -> CommandResult:
        """Install/upgrade the listed packages. dry_run=True must not change system state."""

    @abstractmethod
    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        """Downgrade (name, version) pairs — used by rollback."""

    @abstractmethod
    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:
        """Run the native integrity check (e.g. `dpkg -V`, `rpm -V`)."""

    def reboot_required(self) -> bool:  # overridable per-OS
        return False
