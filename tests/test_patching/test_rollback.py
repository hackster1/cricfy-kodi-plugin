from __future__ import annotations

import pytest

from patching.adapters.base import CommandResult, Package
from patching.errors import RollbackError
from patching.rollback import RollbackPlan, Snapshot, load_snapshot, save_snapshot


def test_snapshot_capture_uses_adapter(fake_adapter, platform_linux):
    fake_adapter.installed = [Package("curl", "7.0"), Package("jq", "1.5")]
    snap = Snapshot.capture(fake_adapter, platform_linux.os)
    assert snap.platform == "linux"
    assert snap.package_manager == "fake"
    assert len(snap.packages) == 2


def test_snapshot_round_trip(tmp_path, fake_adapter):
    fake_adapter.installed = [Package("curl", "7.0")]
    snap = Snapshot.capture(fake_adapter, "linux")
    path = save_snapshot(snap, tmp_path / "snap.json")
    assert path.exists()
    round_tripped = load_snapshot(path)
    assert round_tripped == snap


def test_snapshot_diff_detects_changes():
    snap = Snapshot(
        taken_at="t",
        platform="linux",
        package_manager="apt",
        packages=(Package("curl", "7.0"), Package("jq", "1.5")),
    )
    added, removed, changed = snap.diff(
        [Package("curl", "7.1"), Package("htop", "3.0")]
    )
    assert [p.name for p in added] == ["htop"]
    assert [p.name for p in removed] == ["jq"]
    assert len(changed) == 1
    assert changed[0][0].version == "7.0"
    assert changed[0][1].version == "7.1"


def test_rollback_plan_executes_in_lifo_order(fake_adapter):
    plan = RollbackPlan()
    plan.push_downgrade([("a", "1.0"), ("b", "2.0")])
    plan.push_command(["systemctl", "restart", "foo"])
    plan.execute(fake_adapter)

    # LIFO: command should run before downgrade
    kinds = [c["kind"] for c in fake_adapter.calls]
    assert kinds == ["run", "downgrade"]
    assert fake_adapter.calls[0]["args"] == ["systemctl", "restart", "foo"]
    assert fake_adapter.calls[1]["targets"] == [("a", "1.0"), ("b", "2.0")]


def test_rollback_plan_raises_on_unknown_kind(fake_adapter):
    plan = RollbackPlan()
    from patching.rollback import RollbackAction

    plan.actions.append(RollbackAction(kind="evil"))
    with pytest.raises(RollbackError):
        plan.execute(fake_adapter)


def test_empty_plan_executes_cleanly(fake_adapter):
    RollbackPlan().execute(fake_adapter)
    assert fake_adapter.calls == []
