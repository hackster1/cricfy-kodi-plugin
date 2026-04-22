"""Snapshots and rollback plans.

A Snapshot is a point-in-time list of installed packages plus any custom
command state captured by runbook steps. A RollbackPlan is the ordered
sequence of adapter calls + explicit runbook commands needed to reverse
a (partially) applied transaction.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from patching.adapters.base import CommandResult, Package, PatchAdapter
from patching.errors import RollbackError


@dataclass(frozen=True)
class Snapshot:
    taken_at: str
    platform: str
    package_manager: str
    packages: tuple[Package, ...]

    @classmethod
    def capture(cls, adapter: PatchAdapter, platform_os: str) -> "Snapshot":
        return cls(
            taken_at=datetime.now(timezone.utc).isoformat(),
            platform=platform_os,
            package_manager=adapter.name,
            packages=tuple(adapter.list_installed()),
        )

    def to_dict(self) -> dict:
        return {
            "taken_at": self.taken_at,
            "platform": self.platform,
            "package_manager": self.package_manager,
            "packages": [{"name": p.name, "version": p.version} for p in self.packages],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Snapshot":
        return cls(
            taken_at=data["taken_at"],
            platform=data["platform"],
            package_manager=data["package_manager"],
            packages=tuple(
                Package(p["name"], p["version"]) for p in data.get("packages", [])
            ),
        )

    def diff(self, current: Sequence[Package]) -> tuple[list[Package], list[Package], list[tuple[Package, Package]]]:
        """Return (added, removed, changed) between this snapshot and `current`.

        - added:   in current but not in snapshot
        - removed: in snapshot but not in current
        - changed: (snapshot_pkg, current_pkg) pairs where version differs
        """
        before = {p.name: p for p in self.packages}
        after = {p.name: p for p in current}
        added = [p for name, p in after.items() if name not in before]
        removed = [p for name, p in before.items() if name not in after]
        changed = [
            (before[name], after[name])
            for name in before.keys() & after.keys()
            if before[name].version != after[name].version
        ]
        return added, removed, changed


@dataclass
class RollbackPlan:
    """An ordered list of actions that reverses a (partial) apply.

    Built by the Runner as each step succeeds, so on failure we roll back
    in LIFO order with guaranteed symmetry.
    """

    actions: list["RollbackAction"] = field(default_factory=list)

    def push_downgrade(self, targets: Sequence[tuple[str, str]]) -> None:
        if targets:
            self.actions.append(RollbackAction(kind="downgrade", targets=tuple(targets)))

    def push_command(self, command: Sequence[str]) -> None:
        self.actions.append(RollbackAction(kind="command", command=tuple(command)))

    def execute(self, adapter: PatchAdapter) -> list[CommandResult]:
        results: list[CommandResult] = []
        errors: list[str] = []
        # LIFO: undo most recent first.
        for action in reversed(self.actions):
            try:
                results.append(action.execute(adapter))
            except Exception as exc:  # pragma: no cover - defensive
                errors.append(f"{action}: {exc}")
        if errors:
            raise RollbackError("; ".join(errors))
        return results

    def __len__(self) -> int:
        return len(self.actions)


@dataclass(frozen=True)
class RollbackAction:
    kind: str  # 'downgrade' | 'command'
    targets: tuple[tuple[str, str], ...] = ()
    command: tuple[str, ...] = ()

    def execute(self, adapter: PatchAdapter) -> CommandResult:
        if self.kind == "downgrade":
            return adapter.downgrade(self.targets)
        if self.kind == "command":
            return adapter.run(self.command)
        raise RollbackError(f"unknown rollback action kind: {self.kind!r}")


def save_snapshot(snapshot: Snapshot, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(snapshot.to_dict(), indent=2), encoding="utf-8")
    return p


def load_snapshot(path: str | Path) -> Snapshot:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Snapshot.from_dict(data)
