from __future__ import annotations

from patching.adapters.base import CommandResult, Package, UpdateCandidate
from patching.runbook import parse_runbook
from patching.runner import Runner
from patching.transaction import TransactionLog, TransactionStatus


def _rb(steps):
    return parse_runbook({"name": "rb", "steps": steps})


def test_successful_apply_records_transaction(fake_adapter, platform_linux, tmp_log_dir):
    fake_adapter.installed = [Package("curl", "7.0")]
    fake_adapter.updates = [UpdateCandidate("curl", "7.0", "7.1")]

    runner = Runner(fake_adapter, platform_linux, TransactionLog(tmp_log_dir))
    result = runner.apply(
        _rb(
            [
                {
                    "name": "update-curl",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["curl"],
                }
            ]
        )
    )
    assert result.ok()
    assert result.status == TransactionStatus.APPLIED
    assert result.applied_steps == ["update-curl"]

    tx = TransactionLog(tmp_log_dir).load(result.transaction_id)
    assert tx.status == TransactionStatus.APPLIED.value
    assert tx.rollback_actions  # a downgrade action was recorded


def test_failed_apply_triggers_rollback(fake_adapter, platform_linux, tmp_log_dir):
    fake_adapter.installed = [Package("curl", "7.0"), Package("jq", "1.5")]
    fake_adapter.updates = [
        UpdateCandidate("curl", "7.0", "7.1"),
        UpdateCandidate("jq", "1.5", "1.6"),
    ]
    # First apply_updates call succeeds, second fails.
    call_count = {"n": 0}
    original = fake_adapter.apply_updates

    def flaky(packages, dry_run=False):
        call_count["n"] += 1
        if call_count["n"] == 2:
            return CommandResult(tuple(packages), 1, "", "upgrade hit a conflict")
        return original(packages, dry_run=dry_run)

    fake_adapter.apply_updates = flaky  # type: ignore[assignment]

    runner = Runner(fake_adapter, platform_linux, TransactionLog(tmp_log_dir))
    result = runner.apply(
        _rb(
            [
                {
                    "name": "update-curl",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["curl"],
                },
                {
                    "name": "update-jq",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["jq"],
                },
            ]
        )
    )
    assert not result.ok()
    assert result.failed_step == "update-jq"
    assert result.rolled_back

    # The first step's downgrade must have been invoked as part of rollback.
    downgrades = [c for c in fake_adapter.calls if c["kind"] == "downgrade"]
    assert downgrades, "expected a downgrade during rollback"
    assert downgrades[0]["targets"] == [("curl", "7.0")]


def test_verify_hook_failure_triggers_rollback(fake_adapter, platform_linux, tmp_log_dir):
    fake_adapter.installed = [Package("curl", "7.0")]
    fake_adapter.updates = [UpdateCandidate("curl", "7.0", "7.1")]

    # Any run() for ['curl', '--version'] returns non-zero (simulating broken binary).
    fake_adapter.scripted_runs.append(
        (lambda argv: argv == ("curl", "--version"),
         CommandResult(("curl", "--version"), 1, "", "segfault")),
    )

    runner = Runner(fake_adapter, platform_linux, TransactionLog(tmp_log_dir))
    result = runner.apply(
        _rb(
            [
                {
                    "name": "update-curl",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["curl"],
                    "verify": [["curl", "--version"]],
                }
            ]
        )
    )
    assert not result.ok()
    assert result.rolled_back
    downgrades = [c for c in fake_adapter.calls if c["kind"] == "downgrade"]
    assert downgrades and downgrades[0]["targets"] == [("curl", "7.0")]


def test_test_mode_does_not_change_state(fake_adapter, platform_linux, tmp_log_dir):
    fake_adapter.updates = [UpdateCandidate("curl", "7.0", "7.1")]
    runner = Runner(fake_adapter, platform_linux, TransactionLog(tmp_log_dir))
    result = runner.test(
        _rb(
            [
                {
                    "name": "update-curl",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["curl"],
                }
            ]
        )
    )
    assert result.ok()
    apply_calls = [c for c in fake_adapter.calls if c["kind"] == "apply_updates"]
    assert len(apply_calls) == 1 and apply_calls[0]["dry_run"] is True
    # No transaction was persisted in test mode.
    assert list(TransactionLog(tmp_log_dir).list()) == []


def test_rollback_by_transaction_id_replays_actions(
    fake_adapter, platform_linux, tmp_log_dir
):
    fake_adapter.installed = [Package("curl", "7.0")]
    fake_adapter.updates = [UpdateCandidate("curl", "7.0", "7.1")]
    runner = Runner(fake_adapter, platform_linux, TransactionLog(tmp_log_dir))
    apply_result = runner.apply(
        _rb(
            [
                {
                    "name": "u",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["curl"],
                }
            ]
        )
    )
    before_rollback_calls = len(fake_adapter.calls)

    rollback_result = runner.rollback(apply_result.transaction_id)
    assert rollback_result.status == TransactionStatus.ROLLED_BACK
    new_calls = fake_adapter.calls[before_rollback_calls:]
    assert any(c["kind"] == "downgrade" for c in new_calls)


def test_skipped_os_steps_are_not_applied(fake_adapter, platform_linux, tmp_log_dir):
    fake_adapter.updates = []
    runner = Runner(fake_adapter, platform_linux, TransactionLog(tmp_log_dir))
    result = runner.apply(
        _rb(
            [
                {
                    "name": "only-windows",
                    "type": "update",
                    "target_os": ["windows"],
                    "packages": ["KB5"],
                }
            ]
        )
    )
    assert result.ok()
    assert result.applied_steps == []
