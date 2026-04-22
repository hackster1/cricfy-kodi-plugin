"""Parser-focused adapter tests. We inject a fake subprocess runner so the
real package managers never execute, and check that each adapter parses
realistic output correctly."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pytest

from patching.adapters.linux import AptAdapter, DnfAdapter, PacmanAdapter, ZypperAdapter
from patching.adapters.macos import SoftwareUpdateAdapter
from patching.adapters.windows import WingetAdapter, _parse_winget_table, _parse_ps_json


@dataclass
class _Proc:
    returncode: int
    stdout: str
    stderr: str = ""


def _runner_factory(fixtures: dict[tuple[str, ...], _Proc]) -> Callable:
    """Build a subprocess.run stand-in driven by command -> _Proc fixtures.

    Fixtures may use a prefix-match key: the longest matching prefix wins.
    """

    def run(args, capture_output, text, timeout, check):
        argv = tuple(args)
        best: tuple[tuple[str, ...], _Proc] | None = None
        for key, proc in fixtures.items():
            if argv[: len(key)] == key:
                if best is None or len(key) > len(best[0]):
                    best = (key, proc)
        if best is None:
            return _Proc(127, "", f"no fixture for {argv}")
        return best[1]

    return run


def test_apt_list_installed_parses_dpkg_output():
    run = _runner_factory(
        {
            ("dpkg-query",): _Proc(
                0,
                "curl\t7.88.1-10\n"
                "jq\t1.6-2.1\n"
                "broken-line-without-tab\n",
            )
        }
    )
    adapter = AptAdapter(runner=run)
    pkgs = adapter.list_installed()
    assert [(p.name, p.version) for p in pkgs] == [("curl", "7.88.1-10"), ("jq", "1.6-2.1")]


def test_apt_list_updates_parses_upgradable_rows():
    output = (
        "Listing... Done\n"
        "curl/jammy-security 7.88.1-10ubuntu1 amd64 [upgradable from: 7.88.1-9]\n"
        "jq/jammy 1.6-2.1 amd64 [upgradable from: 1.6-1]\n"
        "garbage line\n"
    )
    run = _runner_factory(
        {
            ("apt-get", "update"): _Proc(0, ""),
            ("apt", "list", "--upgradable"): _Proc(0, output),
        }
    )
    adapter = AptAdapter(runner=run)
    updates = adapter.list_updates()
    names = [u.name for u in updates]
    assert names == ["curl", "jq"]
    assert updates[0].security is True  # "-security" in line
    assert updates[0].current_version == "7.88.1-9"
    assert updates[0].target_version == "7.88.1-10ubuntu1"


def test_apt_apply_updates_dry_run_adds_flag():
    captured: list[tuple[str, ...]] = []

    def run(args, capture_output, text, timeout, check):
        captured.append(tuple(args))
        return _Proc(0, "", "")

    adapter = AptAdapter(runner=run)
    adapter.apply_updates(["curl"], dry_run=True)
    assert captured[-1] == (
        "apt-get", "install", "-y", "--only-upgrade", "--dry-run", "curl",
    )


def test_dnf_list_updates_parses_three_column_rows():
    run = _runner_factory(
        {
            ("dnf", "-q", "check-update"): _Proc(
                100,
                "curl.x86_64    7.88.1-1.fc40    fedora\n"
                "jq.x86_64      1.7-2.fc40       updates\n"
                "\n"
                "Obsoleting Packages\n",
            ),
            ("dnf", "-q", "updateinfo"): _Proc(0, ""),  # no security flagged
        }
    )
    adapter = DnfAdapter(runner=run)
    updates = adapter.list_updates()
    assert [u.name for u in updates] == ["curl", "jq"]


def test_zypper_list_updates_parses_pipe_rows():
    output = (
        "S | Repository   | Name | Current Version | Available Version | Arch\n"
        "--+--------------+------+-----------------+-------------------+-----\n"
        "v | repo         | curl | 7.88.1          | 7.88.2            | x86_64\n"
        "  | repo         | skip | 1.0             | 2.0               | x86_64\n"
    )
    run = _runner_factory({("zypper", "--quiet", "list-updates"): _Proc(0, output)})
    adapter = ZypperAdapter(runner=run)
    updates = adapter.list_updates()
    assert [u.name for u in updates] == ["curl"]
    assert updates[0].current_version == "7.88.1"


def test_pacman_list_updates_parses_arrow_rows():
    run = _runner_factory(
        {
            ("pacman", "-Sy"): _Proc(0, ""),
            ("pacman", "-Qu"): _Proc(
                0,
                "curl 7.88.1-1 -> 7.88.2-1\nignored line\n",
            ),
        }
    )
    adapter = PacmanAdapter(runner=run)
    updates = adapter.list_updates()
    assert [u.name for u in updates] == ["curl"]
    assert updates[0].target_version == "7.88.2-1"


def test_softwareupdate_parses_labels_and_restart_hint():
    output = (
        "Software Update Tool\n"
        "\n"
        "Finding available software\n"
        "Software Update found the following new or updated software:\n"
        "   * Label: Safari-17.4\n"
        "\tTitle: Safari, Version: 17.4, Size: 120000K, Recommended: YES, Action: restart,\n"
        "   * Label: Command Line Tools\n"
        "\tTitle: Command Line Tools for Xcode, Version: 15.3, Size: 500000K, Recommended: YES,\n"
    )
    run = _runner_factory({("softwareupdate", "-l"): _Proc(0, output)})
    adapter = SoftwareUpdateAdapter(runner=run)
    updates = adapter.list_updates()
    assert {u.name for u in updates} == {"Safari-17.4", "Command Line Tools"}
    safari = next(u for u in updates if u.name == "Safari-17.4")
    assert safari.requires_reboot is True


def test_winget_table_parser_handles_spaces_in_ids():
    table = (
        "Name                Id                                Version   Available Source\n"
        "------------------- --------------------------------- --------- --------- ------\n"
        "Visual Studio Code  Microsoft.VisualStudioCode        1.88.0    1.89.0    winget\n"
        "PowerShell          Microsoft.PowerShell              7.4.0     7.4.1     winget\n"
    )
    rows = _parse_winget_table(table)
    assert rows[0]["Id"] == "Microsoft.VisualStudioCode"
    assert rows[0]["Version"] == "1.88.0"
    assert rows[0]["Available"] == "1.89.0"
    assert rows[1]["Id"] == "Microsoft.PowerShell"


def test_winget_list_updates_uses_table_parser():
    table = (
        "Name               Id                          Version  Available Source\n"
        "------------------ --------------------------- -------- --------- ------\n"
        "VSCode             Microsoft.VisualStudioCode  1.88.0   1.89.0    winget\n"
    )
    run = _runner_factory({("winget", "upgrade"): _Proc(0, table)})
    adapter = WingetAdapter(runner=run)
    updates = adapter.list_updates()
    assert [u.name for u in updates] == ["Microsoft.VisualStudioCode"]
    assert updates[0].target_version == "1.89.0"


def test_ps_json_parser_accepts_object_or_array():
    assert _parse_ps_json("") == []
    assert _parse_ps_json("{\"KB\": \"KB123\"}") == [{"KB": "KB123"}]
    assert _parse_ps_json("[{\"KB\":\"a\"},{\"KB\":\"b\"}]") == [
        {"KB": "a"},
        {"KB": "b"},
    ]
    assert _parse_ps_json("not-json") == []
