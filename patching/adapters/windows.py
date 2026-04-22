"""Windows adapters: winget (preferred) and PSWindowsUpdate (for OS patches)."""

from __future__ import annotations

import json
import re
import shlex
from typing import Sequence

from patching.adapters.base import (
    CommandResult,
    Package,
    PatchAdapter,
    UpdateCandidate,
)


class WingetAdapter(PatchAdapter):
    name = "winget"

    def _winget(self, *args: str, timeout: int = 600) -> CommandResult:
        return self.run(
            ["winget", *args, "--accept-source-agreements", "--disable-interactivity"],
            timeout=timeout,
        )

    def list_installed(self) -> list[Package]:
        res = self._winget("list")
        packages: list[Package] = []
        for line in _parse_winget_table(res.stdout):
            if line.get("Id") and line.get("Version"):
                packages.append(Package(line["Id"], line["Version"]))
        return packages

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        res = self._winget("upgrade")
        want = set(packages or [])
        candidates: list[UpdateCandidate] = []
        for row in _parse_winget_table(res.stdout):
            pkg_id = row.get("Id")
            current = row.get("Version")
            target = row.get("Available")
            if not (pkg_id and current and target):
                continue
            if want and pkg_id not in want:
                continue
            candidates.append(
                UpdateCandidate(
                    name=pkg_id,
                    current_version=current,
                    target_version=target,
                )
            )
        return candidates

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        if dry_run:
            return self._winget("upgrade", *packages)
        if packages:
            # winget upgrades one id per invocation for deterministic results.
            last: CommandResult | None = None
            for p in packages:
                last = self._winget(
                    "upgrade", "--id", p, "--silent", "--accept-package-agreements",
                    timeout=1800,
                )
                if not last.ok:
                    return last
            return last or self._winget("upgrade")
        return self._winget(
            "upgrade", "--all", "--silent", "--accept-package-agreements",
            timeout=3600,
        )

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        last: CommandResult | None = None
        for name, version in targets:
            last = self._winget(
                "install",
                "--id",
                name,
                "--version",
                version,
                "--silent",
                "--accept-package-agreements",
                "--force",
                timeout=1800,
            )
            if not last.ok:
                return last
        return last or self._winget("list")

    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:
        # winget has no verify; fall back to listing the specific ids.
        if not packages:
            return self._winget("list")
        last: CommandResult | None = None
        for p in packages:
            last = self._winget("list", "--id", p)
        return last or self._winget("list")


class PSWindowsUpdateAdapter(PatchAdapter):
    """Wraps the PSWindowsUpdate PowerShell module for OS-level KBs."""

    name = "psw"

    def _ps(self, script: str, timeout: int = 1800) -> CommandResult:
        # -NoProfile keeps this deterministic in CI-style environments.
        return self.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=timeout,
        )

    def list_installed(self) -> list[Package]:
        res = self._ps(
            "Get-HotFix | Select-Object HotFixID, Description | ConvertTo-Json -Compress"
        )
        packages: list[Package] = []
        for row in _parse_ps_json(res.stdout):
            hid = row.get("HotFixID")
            desc = row.get("Description") or ""
            if hid:
                packages.append(Package(hid, desc))
        return packages

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        res = self._ps(
            "Import-Module PSWindowsUpdate -ErrorAction Stop; "
            "Get-WindowsUpdate | Select-Object KB, Title, Size, RebootRequired "
            "| ConvertTo-Json -Compress"
        )
        want = set(packages or [])
        candidates: list[UpdateCandidate] = []
        for row in _parse_ps_json(res.stdout):
            kb = row.get("KB") or row.get("KBArticleIDs")
            if not kb:
                continue
            if want and kb not in want:
                continue
            candidates.append(
                UpdateCandidate(
                    name=str(kb),
                    current_version="missing",
                    target_version=str(row.get("Title", "available")),
                    requires_reboot=bool(row.get("RebootRequired")),
                    size_bytes=_coerce_int(row.get("Size")),
                    security=("security" in str(row.get("Title", "")).lower()),
                )
            )
        return candidates

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        if dry_run:
            return self.list_updates_raw(packages)
        id_filter = ""
        if packages:
            quoted = ",".join(f"'{shlex.quote(p)}'" for p in packages)
            id_filter = f"-KBArticleID @({quoted}) "
        script = (
            "Import-Module PSWindowsUpdate -ErrorAction Stop; "
            f"Install-WindowsUpdate {id_filter}-AcceptAll -IgnoreReboot -Confirm:$false"
        )
        return self._ps(script, timeout=7200)

    def list_updates_raw(self, packages: Sequence[str]) -> CommandResult:
        quoted = ",".join(f"'{shlex.quote(p)}'" for p in packages)
        script = (
            "Import-Module PSWindowsUpdate -ErrorAction Stop; "
            f"Get-WindowsUpdate -KBArticleID @({quoted}) | ConvertTo-Json -Compress"
        )
        return self._ps(script)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        # OS updates are removed with Remove-WindowsUpdate; there is no
        # true downgrade, so we uninstall the KB instead.
        last: CommandResult | None = None
        for name, _version in targets:
            script = (
                "Import-Module PSWindowsUpdate -ErrorAction Stop; "
                f"Remove-WindowsUpdate -KBArticleID '{shlex.quote(name)}' "
                "-NoRestart -Confirm:$false"
            )
            last = self._ps(script, timeout=3600)
            if not last.ok:
                return last
        return last or self._ps("Get-HotFix | Out-Null")

    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:
        # sfc /scannow is the closest OS-level integrity check.
        return self.run(["sfc", "/scannow"], timeout=3600)

    def reboot_required(self) -> bool:
        res = self._ps(
            "Import-Module PSWindowsUpdate -ErrorAction SilentlyContinue; "
            "(Get-WURebootStatus -Silent 2>$null) | ConvertTo-Json -Compress"
        )
        return "true" in res.stdout.lower()


# ---- helpers ----------------------------------------------------------------


def _parse_winget_table(output: str) -> list[dict[str, str]]:
    """Parse winget's human-formatted table into a list of dicts.

    winget prints a column header line, a row of dashes, and then data rows.
    We derive column spans from the dash row so IDs with spaces don't break.
    """
    lines = [ln for ln in output.splitlines() if ln.strip()]
    header_idx = None
    for i, ln in enumerate(lines[:-1]):
        if re.match(r"^-{3,}(\s+-{3,})+\s*$", lines[i + 1]):
            header_idx = i
            break
    if header_idx is None:
        return []
    header = lines[header_idx]
    dashes = lines[header_idx + 1]
    spans: list[tuple[int, int, str]] = []
    for m in re.finditer(r"-+", dashes):
        start, end = m.start(), m.end()
        name = header[start:end].strip() or header[start:].split()[0]
        spans.append((start, end, name))
    rows: list[dict[str, str]] = []
    for ln in lines[header_idx + 2:]:
        if set(ln.strip()) <= {"-"}:
            continue
        row: dict[str, str] = {}
        for i, (start, _end, name) in enumerate(spans):
            end = spans[i + 1][0] if i + 1 < len(spans) else len(ln)
            row[name] = ln[start:end].strip()
        rows.append(row)
    return rows


def _parse_ps_json(output: str) -> list[dict]:
    text = output.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    return []


def _coerce_int(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
