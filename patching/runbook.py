"""Runbook schema + loader.

A runbook is a declarative patching plan in JSON. Every step has:
  - type: one of 'update', 'command', 'wait_for_reboot', 'verify'
  - explicit pre_check / verify / rollback commands where applicable
  - target_os: which OSes it applies to (so one runbook can span platforms)

Runbooks are validated eagerly so the Runner never sees an ill-formed step.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Sequence

from patching.errors import RunbookError, RunbookValidationError


StepType = Literal["update", "command", "wait_for_reboot", "verify"]
_STEP_TYPES: tuple[StepType, ...] = ("update", "command", "wait_for_reboot", "verify")
_VALID_OS = {"linux", "macos", "windows", "*"}


@dataclass(frozen=True)
class Step:
    name: str
    type: StepType
    target_os: tuple[str, ...] = ("*",)
    # For type='update'
    packages: tuple[str, ...] = ()
    # For type='command' / 'verify' / pre/post hooks
    command: tuple[str, ...] = ()
    # Hooks (command sequences). Each is a list of argv lists.
    pre_check: tuple[tuple[str, ...], ...] = ()
    verify: tuple[tuple[str, ...], ...] = ()
    rollback: tuple[tuple[str, ...], ...] = ()
    # Allow a step to opt-out of rollback (e.g. a wait_for_reboot has none).
    allow_no_rollback: bool = False
    # Seconds; applied to subprocess and to 'wait_for_reboot' polling.
    timeout: int = 1800

    def applies_to(self, os_name: str) -> bool:
        return "*" in self.target_os or os_name in self.target_os


@dataclass(frozen=True)
class Runbook:
    name: str
    description: str
    steps: tuple[Step, ...]
    version: str = "1"
    requires_elevation: bool = True
    # Global hooks that wrap the whole run
    global_pre_check: tuple[tuple[str, ...], ...] = ()
    global_post_verify: tuple[tuple[str, ...], ...] = ()

    def steps_for(self, os_name: str) -> tuple[Step, ...]:
        return tuple(s for s in self.steps if s.applies_to(os_name))


def load_runbook(path: str | Path) -> Runbook:
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RunbookError(f"runbook not found: {p}") from exc
    except json.JSONDecodeError as exc:
        raise RunbookValidationError(f"invalid JSON in {p}: {exc.msg}") from exc
    return _build_runbook(raw, source=str(p))


def parse_runbook(data: dict[str, Any]) -> Runbook:
    return _build_runbook(data, source="<memory>")


# ---- internals --------------------------------------------------------------


def _build_runbook(data: dict[str, Any], source: str) -> Runbook:
    _require(data, "name", str, source)
    _require(data, "steps", list, source)
    steps_raw = data["steps"]
    if not steps_raw:
        raise RunbookValidationError(f"{source}: runbook has zero steps")

    steps = tuple(_build_step(s, source, idx) for idx, s in enumerate(steps_raw))
    _check_names_unique(steps, source)
    _check_rollback_present(steps, source)
    return Runbook(
        name=data["name"],
        description=str(data.get("description", "")),
        version=str(data.get("version", "1")),
        requires_elevation=bool(data.get("requires_elevation", True)),
        steps=steps,
        global_pre_check=_to_cmd_list(data.get("global_pre_check", []), source, "global_pre_check"),
        global_post_verify=_to_cmd_list(
            data.get("global_post_verify", []), source, "global_post_verify"
        ),
    )


def _build_step(raw: Any, source: str, idx: int) -> Step:
    ctx = f"{source}: step[{idx}]"
    if not isinstance(raw, dict):
        raise RunbookValidationError(f"{ctx} must be an object")

    name = raw.get("name") or f"step-{idx}"
    step_type = raw.get("type")
    if step_type not in _STEP_TYPES:
        raise RunbookValidationError(
            f"{ctx} has unknown type {step_type!r}; expected one of {_STEP_TYPES}"
        )

    target_os = tuple(raw.get("target_os", ["*"]))
    for os_name in target_os:
        if os_name not in _VALID_OS:
            raise RunbookValidationError(
                f"{ctx}: unknown target_os {os_name!r}; expected {_VALID_OS}"
            )

    packages = tuple(raw.get("packages", []))
    command = tuple(raw.get("command", []))

    # Type-specific required fields
    if step_type == "update" and not packages:
        raise RunbookValidationError(f"{ctx}: 'update' step requires non-empty 'packages'")
    if step_type in ("command", "verify") and not command:
        raise RunbookValidationError(f"{ctx}: {step_type!r} step requires 'command'")

    return Step(
        name=str(name),
        type=step_type,
        target_os=target_os,
        packages=packages,
        command=command,
        pre_check=_to_cmd_list(raw.get("pre_check", []), source, f"step[{idx}].pre_check"),
        verify=_to_cmd_list(raw.get("verify", []), source, f"step[{idx}].verify"),
        rollback=_to_cmd_list(raw.get("rollback", []), source, f"step[{idx}].rollback"),
        allow_no_rollback=bool(raw.get("allow_no_rollback", step_type == "wait_for_reboot")),
        timeout=int(raw.get("timeout", 1800)),
    )


def _to_cmd_list(value: Any, source: str, field_name: str) -> tuple[tuple[str, ...], ...]:
    if not isinstance(value, list):
        raise RunbookValidationError(f"{source}: {field_name} must be a list of argv lists")
    result: list[tuple[str, ...]] = []
    for i, cmd in enumerate(value):
        if not isinstance(cmd, list) or not all(isinstance(x, str) for x in cmd):
            raise RunbookValidationError(
                f"{source}: {field_name}[{i}] must be a list of strings"
            )
        if not cmd:
            raise RunbookValidationError(f"{source}: {field_name}[{i}] is empty")
        result.append(tuple(cmd))
    return tuple(result)


def _check_names_unique(steps: Sequence[Step], source: str) -> None:
    seen: set[str] = set()
    for s in steps:
        if s.name in seen:
            raise RunbookValidationError(f"{source}: duplicate step name {s.name!r}")
        seen.add(s.name)


def _check_rollback_present(steps: Sequence[Step], source: str) -> None:
    for s in steps:
        if s.allow_no_rollback:
            continue
        # 'update' steps get automatic rollback via the adapter; other types
        # must have an explicit rollback plan.
        if s.type in ("update",):
            continue
        if not s.rollback:
            raise RunbookValidationError(
                f"{source}: step {s.name!r} has no rollback; set "
                "'allow_no_rollback': true or supply a 'rollback' command list"
            )


def _require(data: dict, key: str, typ: type, source: str) -> None:
    if key not in data:
        raise RunbookValidationError(f"{source}: missing required field {key!r}")
    if not isinstance(data[key], typ):
        raise RunbookValidationError(
            f"{source}: field {key!r} must be {typ.__name__}, got {type(data[key]).__name__}"
        )
