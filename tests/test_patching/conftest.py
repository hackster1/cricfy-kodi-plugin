"""Shared fixtures: a fake adapter and platform that run entirely in memory."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Sequence

import pytest

from patching.adapters.base import CommandResult, Package, PatchAdapter, UpdateCandidate
from patching.platform_info import PlatformInfo


@dataclass
class FakeAdapter(PatchAdapter):
    """Deterministic adapter for tests. No subprocess calls ever.

    Use `script` to pre-queue responses for arbitrary `run()` calls made by
    hooks/verify/rollback commands. Falls back to an OK result.
    """

    name: str = "fake"
    requires_elevation: bool = False
    installed: list[Package] = field(default_factory=list)
    updates: list[UpdateCandidate] = field(default_factory=list)
    apply_result: CommandResult = field(
        default_factory=lambda: CommandResult((), 0, "", "")
    )
    downgrade_result: CommandResult = field(
        default_factory=lambda: CommandResult((), 0, "", "")
    )
    verify_result: CommandResult = field(
        default_factory=lambda: CommandResult((), 0, "", "")
    )
    # Queue of (predicate, result) for run() calls, FIFO.
    scripted_runs: list[tuple[Callable[[Sequence[str]], bool], CommandResult]] = field(
        default_factory=list
    )
    default_run: CommandResult = field(
        default_factory=lambda: CommandResult((), 0, "", "")
    )
    calls: list[dict] = field(default_factory=list)
    reboot: bool = False

    def __post_init__(self) -> None:
        # Skip PatchAdapter.__init__ — we don't need a subprocess runner.
        pass

    def run(self, args, check: bool = False, timeout: int = 600):  # type: ignore[override]
        argv = tuple(args)
        self.calls.append({"kind": "run", "args": list(argv)})
        for i, (pred, result) in enumerate(self.scripted_runs):
            if pred(argv):
                self.scripted_runs.pop(i)
                return result
        return CommandResult(argv, self.default_run.returncode, self.default_run.stdout, self.default_run.stderr)

    def list_installed(self):
        self.calls.append({"kind": "list_installed"})
        return list(self.installed)

    def list_updates(self, packages=None):
        self.calls.append({"kind": "list_updates", "packages": list(packages or [])})
        if packages:
            want = set(packages)
            return [c for c in self.updates if c.name in want]
        return list(self.updates)

    def apply_updates(self, packages, dry_run: bool = False):
        self.calls.append(
            {"kind": "apply_updates", "packages": list(packages), "dry_run": dry_run}
        )
        return self.apply_result

    def downgrade(self, targets):
        self.calls.append({"kind": "downgrade", "targets": list(targets)})
        return self.downgrade_result

    def verify_integrity(self, packages):
        self.calls.append({"kind": "verify_integrity", "packages": list(packages)})
        return self.verify_result

    def reboot_required(self) -> bool:
        return self.reboot


@pytest.fixture
def platform_linux() -> PlatformInfo:
    return PlatformInfo("linux", "6.1", "apt")


@pytest.fixture
def platform_macos() -> PlatformInfo:
    return PlatformInfo("macos", "24.0", "softwareupdate", ("brew",))


@pytest.fixture
def platform_windows() -> PlatformInfo:
    return PlatformInfo("windows", "10.0.22631", "winget")


@pytest.fixture
def fake_adapter() -> FakeAdapter:
    return FakeAdapter()


@pytest.fixture
def tmp_log_dir(tmp_path):
    return tmp_path / "tx"
