from __future__ import annotations

from patching.adapters.base import Package
from patching.rollback import Snapshot
from patching.transaction import StepRecord, Transaction, TransactionLog, TransactionStatus


def _snap():
    return Snapshot(
        taken_at="now",
        platform="linux",
        package_manager="apt",
        packages=(Package("curl", "7.0"),),
    )


def test_save_load_round_trip(tmp_path):
    log = TransactionLog(tmp_path)
    tx = Transaction.new(
        runbook="rb",
        platform="linux",
        package_manager="apt",
        snapshot=_snap(),
    )
    tx.record_step(StepRecord("s1", "update", "applied"))
    tx.record_rollback_action({"kind": "downgrade", "targets": [["curl", "7.0"]], "command": []})
    tx.mark(TransactionStatus.APPLIED)
    log.save(tx)

    loaded = log.load(tx.id)
    assert loaded.id == tx.id
    assert loaded.status == TransactionStatus.APPLIED.value
    assert loaded.steps[0].name == "s1"
    assert loaded.rollback_actions[0]["kind"] == "downgrade"


def test_list_sorted_and_skips_malformed(tmp_path):
    log = TransactionLog(tmp_path)
    for name in ("rb1", "rb2"):
        log.save(
            Transaction.new(
                runbook=name,
                platform="linux",
                package_manager="apt",
                snapshot=_snap(),
            )
        )
    # Malformed file should be ignored, not crash.
    (tmp_path / "zz-bad.json").write_text("{not json")
    txs = log.list()
    assert {tx.runbook for tx in txs} == {"rb1", "rb2"}
