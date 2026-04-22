"""Persistent transaction log.

Every `Runner.apply()` invocation produces a Transaction that is appended
to an on-disk log. The log is the source of truth for:
  - what was attempted (step by step)
  - what state existed before ('snapshot')
  - how to roll back after-the-fact ('rollback_plan')

This lets an operator run `python -m patching rollback <tx-id>` hours
or days later and still restore the previous state.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Iterable

from patching.rollback import Snapshot


DEFAULT_LOG_DIR = Path(
    os.environ.get(
        "PATCHING_LOG_DIR",
        str(Path.home() / ".local" / "state" / "patching" / "transactions"),
    )
)


class TransactionStatus(str, Enum):
    PENDING = "pending"
    APPLIED = "applied"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"
    PARTIAL = "partial"


@dataclass
class StepRecord:
    name: str
    type: str
    status: str
    stdout: str = ""
    stderr: str = ""
    error: str | None = None


@dataclass
class Transaction:
    id: str
    created_at: str
    runbook: str
    platform: str
    package_manager: str
    snapshot: dict
    steps: list[StepRecord] = field(default_factory=list)
    rollback_actions: list[dict] = field(default_factory=list)
    status: str = TransactionStatus.PENDING.value

    @classmethod
    def new(
        cls,
        *,
        runbook: str,
        platform: str,
        package_manager: str,
        snapshot: Snapshot,
    ) -> "Transaction":
        return cls(
            id=uuid.uuid4().hex[:12],
            created_at=datetime.now(timezone.utc).isoformat(),
            runbook=runbook,
            platform=platform,
            package_manager=package_manager,
            snapshot=snapshot.to_dict(),
        )

    def record_step(self, record: StepRecord) -> None:
        self.steps.append(record)

    def record_rollback_action(self, action: dict) -> None:
        self.rollback_actions.append(action)

    def mark(self, status: TransactionStatus) -> None:
        self.status = status.value


class TransactionLog:
    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root else DEFAULT_LOG_DIR
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, tx_id: str) -> Path:
        return self.root / f"{tx_id}.json"

    def save(self, tx: Transaction) -> Path:
        p = self.path_for(tx.id)
        p.write_text(json.dumps(asdict(tx), indent=2), encoding="utf-8")
        return p

    def load(self, tx_id: str) -> Transaction:
        data = json.loads(self.path_for(tx_id).read_text(encoding="utf-8"))
        steps = [StepRecord(**s) for s in data.pop("steps", [])]
        return Transaction(**data, steps=steps)

    def list(self) -> list[Transaction]:
        txs: list[Transaction] = []
        for path in sorted(self.root.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                steps = [StepRecord(**s) for s in data.pop("steps", [])]
                txs.append(Transaction(**data, steps=steps))
            except (json.JSONDecodeError, TypeError, KeyError):
                continue
        return txs
