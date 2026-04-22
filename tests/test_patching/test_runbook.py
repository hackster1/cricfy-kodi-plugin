from __future__ import annotations

import json
from pathlib import Path

import pytest

from patching.errors import RunbookError, RunbookValidationError
from patching.runbook import load_runbook, parse_runbook


def write(tmp_path: Path, data: dict) -> Path:
    p = tmp_path / "rb.json"
    p.write_text(json.dumps(data))
    return p


def test_load_valid_runbook(tmp_path):
    p = write(
        tmp_path,
        {
            "name": "rb1",
            "steps": [
                {
                    "name": "s1",
                    "type": "update",
                    "target_os": ["linux"],
                    "packages": ["curl"],
                }
            ],
        },
    )
    rb = load_runbook(p)
    assert rb.name == "rb1"
    assert len(rb.steps) == 1
    assert rb.steps[0].applies_to("linux")
    assert not rb.steps[0].applies_to("windows")


def test_missing_file_raises_runbook_error(tmp_path):
    with pytest.raises(RunbookError, match="runbook not found"):
        load_runbook(tmp_path / "nope.json")


def test_invalid_json(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{not-json")
    with pytest.raises(RunbookValidationError, match="invalid JSON"):
        load_runbook(p)


def test_missing_required_name():
    with pytest.raises(RunbookValidationError, match="missing required field 'name'"):
        parse_runbook({"steps": [{"name": "x", "type": "update", "packages": ["a"]}]})


def test_zero_steps_rejected():
    with pytest.raises(RunbookValidationError, match="zero steps"):
        parse_runbook({"name": "n", "steps": []})


def test_unknown_step_type():
    with pytest.raises(RunbookValidationError, match="unknown type"):
        parse_runbook({"name": "n", "steps": [{"name": "s", "type": "nuke"}]})


def test_update_requires_packages():
    with pytest.raises(RunbookValidationError, match="requires non-empty 'packages'"):
        parse_runbook(
            {"name": "n", "steps": [{"name": "s", "type": "update", "packages": []}]}
        )


def test_command_step_requires_rollback_unless_opted_out():
    with pytest.raises(RunbookValidationError, match="no rollback"):
        parse_runbook(
            {
                "name": "n",
                "steps": [
                    {"name": "s", "type": "command", "command": ["echo", "x"]}
                ],
            }
        )


def test_command_step_may_opt_out_of_rollback():
    rb = parse_runbook(
        {
            "name": "n",
            "steps": [
                {
                    "name": "s",
                    "type": "command",
                    "command": ["echo", "x"],
                    "allow_no_rollback": True,
                }
            ],
        }
    )
    assert rb.steps[0].allow_no_rollback


def test_duplicate_step_names_rejected():
    with pytest.raises(RunbookValidationError, match="duplicate step name"):
        parse_runbook(
            {
                "name": "n",
                "steps": [
                    {"name": "dup", "type": "update", "packages": ["a"]},
                    {"name": "dup", "type": "update", "packages": ["b"]},
                ],
            }
        )


def test_invalid_target_os():
    with pytest.raises(RunbookValidationError, match="unknown target_os"):
        parse_runbook(
            {
                "name": "n",
                "steps": [
                    {
                        "name": "s",
                        "type": "update",
                        "packages": ["a"],
                        "target_os": ["plan9"],
                    }
                ],
            }
        )


def test_hook_must_be_list_of_argv_lists():
    with pytest.raises(RunbookValidationError, match="must be a list of strings"):
        parse_runbook(
            {
                "name": "n",
                "steps": [
                    {
                        "name": "s",
                        "type": "update",
                        "packages": ["a"],
                        "pre_check": ["not-a-list"],
                    }
                ],
            }
        )


def test_steps_for_filters_by_os():
    rb = parse_runbook(
        {
            "name": "n",
            "steps": [
                {
                    "name": "lin",
                    "type": "update",
                    "packages": ["a"],
                    "target_os": ["linux"],
                },
                {
                    "name": "any",
                    "type": "update",
                    "packages": ["b"],
                    "target_os": ["*"],
                },
            ],
        }
    )
    assert [s.name for s in rb.steps_for("linux")] == ["lin", "any"]
    assert [s.name for s in rb.steps_for("windows")] == ["any"]


def test_wait_for_reboot_defaults_to_no_rollback():
    rb = parse_runbook(
        {
            "name": "n",
            "steps": [{"name": "wait", "type": "wait_for_reboot"}],
        }
    )
    assert rb.steps[0].allow_no_rollback is True
