"""Runner orchestrator.

The Runner ties everything together:

    predict  -> snapshot -> for each step:
                 pre_check -> apply -> verify -> record rollback action
                 on any failure -> execute rollback plan -> mark tx FAILED
    post_verify -> mark tx APPLIED

Two operating modes:
  - test(runbook):  execute in dry-run only. No system state changes.
                    Used to prove a runbook is well-formed and its steps
                    actually produce sensible output on the target.
  - apply(runbook): execute for real with snapshot + rollback plan.

A third mode, rollback(tx_id), replays the inverse of a prior transaction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Sequence

from patching.adapters.base import CommandResult, PatchAdapter
from patching.errors import ApplyError, PatchingError, RollbackError, VerifyError
from patching.impact import ImpactPredictor, ImpactReport
from patching.platform_info import PlatformInfo, detect_platform
from patching.rollback import RollbackPlan, Snapshot
from patching.runbook import Runbook, Step
from patching.transaction import (
    StepRecord,
    Transaction,
    TransactionLog,
    TransactionStatus,
)


@dataclass
class RunResult:
    transaction_id: str
    status: TransactionStatus
    impact: ImpactReport
    applied_steps: list[str] = field(default_factory=list)
    failed_step: str | None = None
    error: str | None = None
    rolled_back: bool = False

    def ok(self) -> bool:
        return self.status == TransactionStatus.APPLIED


class Runner:
    def __init__(
        self,
        adapter: PatchAdapter,
        platform: PlatformInfo | None = None,
        log: TransactionLog | None = None,
        on_event: Callable[[str, dict], None] | None = None,
    ) -> None:
        self.adapter = adapter
        self.platform = platform or detect_platform()
        self.log = log or TransactionLog()
        self._emit = on_event or (lambda *_: None)

    # ---------- public API --------------------------------------------------

    def predict(self, runbook: Runbook) -> ImpactReport:
        return ImpactPredictor(self.adapter, self.platform).predict(runbook)

    def test(self, runbook: Runbook) -> RunResult:
        """Dry-run every step. Does not modify state and skips rollback."""
        impact = self.predict(runbook)
        applied: list[str] = []
        for step in runbook.steps_for(self.platform.os):
            self._emit("step_test", {"step": step.name})
            try:
                self._execute_step(step, dry_run=True)
                applied.append(step.name)
            except PatchingError as exc:
                return RunResult(
                    transaction_id="dry-run",
                    status=TransactionStatus.FAILED,
                    impact=impact,
                    applied_steps=applied,
                    failed_step=step.name,
                    error=str(exc),
                )
        return RunResult(
            transaction_id="dry-run",
            status=TransactionStatus.APPLIED,
            impact=impact,
            applied_steps=applied,
        )

    def apply(self, runbook: Runbook) -> RunResult:
        impact = self.predict(runbook)
        snapshot = Snapshot.capture(self.adapter, self.platform.os)
        tx = Transaction.new(
            runbook=runbook.name,
            platform=self.platform.os,
            package_manager=self.adapter.name,
            snapshot=snapshot,
        )
        self.log.save(tx)
        self._emit("transaction_open", {"tx": tx.id})

        plan = RollbackPlan()
        applied_steps: list[str] = []

        try:
            self._run_hooks(runbook.global_pre_check, stage="global_pre_check")
            for step in runbook.steps_for(self.platform.os):
                self._emit("step_start", {"tx": tx.id, "step": step.name})
                try:
                    self._apply_step(step, plan)
                    tx.record_step(StepRecord(step.name, step.type, "applied"))
                    applied_steps.append(step.name)
                except PatchingError as exc:
                    tx.record_step(
                        StepRecord(
                            step.name,
                            step.type,
                            "failed",
                            error=str(exc),
                            stderr=getattr(exc, "stderr", ""),
                        )
                    )
                    tx.mark(TransactionStatus.FAILED)
                    self.log.save(tx)
                    self._rollback(tx, plan)
                    return RunResult(
                        transaction_id=tx.id,
                        status=TransactionStatus(tx.status),
                        impact=impact,
                        applied_steps=applied_steps,
                        failed_step=step.name,
                        error=str(exc),
                        rolled_back=True,
                    )

            self._run_hooks(runbook.global_post_verify, stage="global_post_verify")
            tx.mark(TransactionStatus.APPLIED)
        finally:
            for action in plan.actions:
                tx.record_rollback_action(
                    {"kind": action.kind, "targets": list(action.targets), "command": list(action.command)}
                )
            self.log.save(tx)

        return RunResult(
            transaction_id=tx.id,
            status=TransactionStatus(tx.status),
            impact=impact,
            applied_steps=applied_steps,
        )

    def rollback(self, tx_id: str) -> RunResult:
        tx = self.log.load(tx_id)
        if tx.status == TransactionStatus.ROLLED_BACK.value:
            raise PatchingError(f"transaction {tx_id} already rolled back")
        plan = RollbackPlan()
        for action in tx.rollback_actions:
            if action["kind"] == "downgrade":
                plan.push_downgrade([tuple(t) for t in action["targets"]])
            elif action["kind"] == "command":
                plan.push_command(action["command"])
        try:
            plan.execute(self.adapter)
            tx.mark(TransactionStatus.ROLLED_BACK)
        except RollbackError as exc:
            tx.mark(TransactionStatus.PARTIAL)
            self.log.save(tx)
            raise
        self.log.save(tx)
        return RunResult(
            transaction_id=tx.id,
            status=TransactionStatus.ROLLED_BACK,
            impact=None,  # type: ignore[arg-type]
            rolled_back=True,
        )

    # ---------- internals ---------------------------------------------------

    def _apply_step(self, step: Step, plan: RollbackPlan) -> None:
        self._run_hooks(step.pre_check, stage=f"{step.name}:pre_check")
        self._execute_step(step, dry_run=False, plan=plan)
        self._run_hooks(step.verify, stage=f"{step.name}:verify", verify_failure=True)

    def _execute_step(
        self,
        step: Step,
        dry_run: bool,
        plan: RollbackPlan | None = None,
    ) -> None:
        if step.type == "update":
            # Capture pre-state so we know what versions to revert to.
            before = {
                p.name: p.version
                for p in self.adapter.list_installed()
                if p.name in set(step.packages)
            }
            result = self.adapter.apply_updates(step.packages, dry_run=dry_run)
            if not result.ok:
                raise ApplyError(step.name, f"apply_updates exit {result.returncode}", result.stderr)
            if plan is not None and before:
                plan.push_downgrade(tuple(before.items()))
        elif step.type == "command":
            if dry_run:
                return  # don't execute arbitrary commands in dry-run
            result = self.adapter.run(step.command, timeout=step.timeout)
            if not result.ok:
                raise ApplyError(step.name, f"command exit {result.returncode}", result.stderr)
            if plan is not None and step.rollback:
                for cmd in step.rollback:
                    plan.push_command(cmd)
        elif step.type == "verify":
            result = self.adapter.run(step.command, timeout=step.timeout)
            if not result.ok:
                raise VerifyError(
                    f"verify step {step.name!r} failed (exit {result.returncode}): {result.stderr.strip()}"
                )
        elif step.type == "wait_for_reboot":
            # We don't actually reboot here — the operator does. Instead,
            # we surface it to the event stream so the CLI can prompt.
            self._emit("reboot_required", {"step": step.name})
        else:  # pragma: no cover - runbook validation catches this
            raise PatchingError(f"unknown step type: {step.type!r}")

    def _run_hooks(
        self,
        hooks: Sequence[Sequence[str]],
        stage: str,
        verify_failure: bool = False,
    ) -> None:
        for cmd in hooks:
            result = self.adapter.run(tuple(cmd))
            self._emit("hook", {"stage": stage, "cmd": list(cmd), "rc": result.returncode})
            if not result.ok:
                if verify_failure:
                    raise VerifyError(
                        f"{stage} command {list(cmd)} failed (exit {result.returncode})"
                    )
                raise ApplyError(stage, f"hook exit {result.returncode}", result.stderr)

    def _rollback(self, tx: Transaction, plan: RollbackPlan) -> None:
        if not plan.actions:
            tx.mark(TransactionStatus.FAILED)
            self.log.save(tx)
            return
        try:
            plan.execute(self.adapter)
            tx.mark(TransactionStatus.ROLLED_BACK)
        except RollbackError as exc:
            tx.mark(TransactionStatus.PARTIAL)
            self._emit("rollback_partial", {"tx": tx.id, "error": str(exc)})
        self.log.save(tx)
