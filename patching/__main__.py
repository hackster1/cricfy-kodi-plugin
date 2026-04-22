"""CLI entry point: `python -m patching <command> ...`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from patching.adapters import get_adapter
from patching.errors import PatchingError
from patching.platform_info import detect_platform
from patching.runbook import load_runbook
from patching.runner import Runner
from patching.transaction import TransactionLog


def _emit(event: str, data: dict) -> None:
    print(f"[{event}] {json.dumps(data, sort_keys=True)}", file=sys.stderr)


def _build_runner(args: argparse.Namespace) -> Runner:
    platform = detect_platform()
    adapter = get_adapter(platform, override=args.adapter)
    log = TransactionLog(args.log_dir) if args.log_dir else TransactionLog()
    return Runner(adapter, platform, log, on_event=_emit if args.verbose else None)


def cmd_detect(args: argparse.Namespace) -> int:
    info = detect_platform()
    print(f"os:              {info.os}")
    print(f"release:         {info.release}")
    print(f"package_manager: {info.package_manager}")
    print(f"extras:          {', '.join(info.extras) or '-'}")
    return 0


def cmd_predict(args: argparse.Namespace) -> int:
    runbook = load_runbook(args.runbook)
    runner = _build_runner(args)
    report = runner.predict(runbook)
    if args.json:
        print(json.dumps({
            "runbook": report.runbook,
            "platform": report.platform,
            "package_manager": report.package_manager,
            "risk": report.risk.value,
            "reboot_required": report.reboot_required,
            "total_packages": report.total_packages,
            "total_download_bytes": report.total_download_bytes,
            "steps": [
                {
                    "name": s.step_name,
                    "type": s.step_type,
                    "risk": s.risk.value,
                    "reboot": s.requires_reboot,
                    "security": s.has_security,
                    "candidates": [
                        {
                            "name": c.name,
                            "current": c.current_version,
                            "target": c.target_version,
                        }
                        for c in s.candidates
                    ],
                }
                for s in report.steps
            ],
        }, indent=2))
    else:
        print(report.format())
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    runbook = load_runbook(args.runbook)
    runner = _build_runner(args)
    result = runner.test(runbook)
    print(f"status: {result.status.value}")
    print(f"applied steps ({len(result.applied_steps)}): {', '.join(result.applied_steps)}")
    if result.failed_step:
        print(f"failed step:   {result.failed_step}")
        print(f"error:         {result.error}")
        return 1
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    runbook = load_runbook(args.runbook)
    runner = _build_runner(args)
    report = runner.predict(runbook)
    if not args.yes:
        print(report.format())
        print()
        if report.risk.value == "high":
            print(
                "WARNING: this patch is HIGH risk (reboot and/or critical pkg changes).",
                file=sys.stderr,
            )
        answer = input("Apply? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("Aborted.")
            return 2
    result = runner.apply(runbook)
    print(f"transaction: {result.transaction_id}")
    print(f"status:      {result.status.value}")
    print(f"applied:     {', '.join(result.applied_steps) or '-'}")
    if not result.ok():
        print(f"failed step: {result.failed_step}", file=sys.stderr)
        print(f"error:       {result.error}", file=sys.stderr)
        print(f"rolled back: {result.rolled_back}", file=sys.stderr)
        return 1
    return 0


def cmd_rollback(args: argparse.Namespace) -> int:
    runner = _build_runner(args)
    result = runner.rollback(args.transaction_id)
    print(f"transaction: {result.transaction_id}")
    print(f"status:      {result.status.value}")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    log = TransactionLog(args.log_dir) if args.log_dir else TransactionLog()
    txs = log.list()
    if not txs:
        print("(no transactions)")
        return 0
    for tx in txs:
        print(f"{tx.id}  {tx.created_at}  {tx.status:<12}  {tx.runbook}  ({tx.platform}/{tx.package_manager})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m patching",
        description="Cross-platform patching with impact prediction, tested runbooks, and explicit rollback.",
    )
    p.add_argument("--adapter", help="force a specific adapter (apt, dnf, winget, ...)")
    p.add_argument("--log-dir", help="directory for transaction log (default: $XDG_STATE_HOME/patching)")
    p.add_argument("-v", "--verbose", action="store_true", help="emit structured events to stderr")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("detect", help="show detected OS + package manager")
    sp.set_defaults(func=cmd_detect)

    sp = sub.add_parser("predict", help="predict impact of a runbook without applying it")
    sp.add_argument("runbook")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_predict)

    sp = sub.add_parser("test", help="dry-run a runbook to prove it's well-formed")
    sp.add_argument("runbook")
    sp.set_defaults(func=cmd_test)

    sp = sub.add_parser("apply", help="apply a runbook with automatic rollback on failure")
    sp.add_argument("runbook")
    sp.add_argument("-y", "--yes", action="store_true", help="skip confirmation prompt")
    sp.set_defaults(func=cmd_apply)

    sp = sub.add_parser("rollback", help="replay the rollback plan of a prior transaction")
    sp.add_argument("transaction_id")
    sp.set_defaults(func=cmd_rollback)

    sp = sub.add_parser("log", help="list recent transactions")
    sp.set_defaults(func=cmd_log)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except PatchingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
