"""Exception hierarchy for the patching system."""


class PatchingError(Exception):
    """Base class for all patching errors."""


class AdapterNotFoundError(PatchingError):
    """No package-manager adapter is available for the detected platform."""


class RunbookError(PatchingError):
    """Problem loading or interpreting a runbook."""


class RunbookValidationError(RunbookError):
    """The runbook is structurally invalid (missing fields, unknown step type, etc.)."""


class ApplyError(PatchingError):
    """A step failed during the apply phase."""

    def __init__(self, step_name: str, message: str, stderr: str = "") -> None:
        super().__init__(f"step '{step_name}' failed: {message}")
        self.step_name = step_name
        self.stderr = stderr


class VerifyError(PatchingError):
    """Post-apply verification failed; rollback should be attempted."""


class RollbackError(PatchingError):
    """Rollback itself failed. The system is in an indeterminate state."""
