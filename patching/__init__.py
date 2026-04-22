"""Cross-platform OS patching system.

Provides impact prediction, tested runbooks, and explicit rollback paths
over Linux (apt/dnf/yum/zypper/pacman), macOS (softwareupdate/brew),
and Windows (winget/PSWindowsUpdate) package managers.
"""

from patching.errors import (
    PatchingError,
    AdapterNotFoundError,
    RunbookError,
    RunbookValidationError,
    ApplyError,
    VerifyError,
    RollbackError,
)
from patching.platform_info import PlatformInfo, detect_platform
from patching.runbook import Runbook, Step, load_runbook
from patching.impact import ImpactPredictor, ImpactReport, RiskLevel
from patching.rollback import Snapshot, RollbackPlan
from patching.transaction import Transaction, TransactionLog, TransactionStatus
from patching.runner import Runner, RunResult
from patching.adapters import get_adapter
from patching.adapters.base import PatchAdapter, Package, UpdateCandidate

__all__ = [
    "PatchingError",
    "AdapterNotFoundError",
    "RunbookError",
    "RunbookValidationError",
    "ApplyError",
    "VerifyError",
    "RollbackError",
    "PlatformInfo",
    "detect_platform",
    "Runbook",
    "Step",
    "load_runbook",
    "ImpactPredictor",
    "ImpactReport",
    "RiskLevel",
    "Snapshot",
    "RollbackPlan",
    "Transaction",
    "TransactionLog",
    "TransactionStatus",
    "Runner",
    "RunResult",
    "get_adapter",
    "PatchAdapter",
    "Package",
    "UpdateCandidate",
]

__version__ = "0.1.0"
