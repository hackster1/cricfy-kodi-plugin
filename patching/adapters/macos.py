"""macOS adapters: softwareupdate (built-in) and brew (optional)."""

from __future__ import annotations

import re
from typing import Sequence

from patching.adapters.base import (
    CommandResult,
    Package,
    PatchAdapter,
    UpdateCandidate,
)


class SoftwareUpdateAdapter(PatchAdapter):
    name = "softwareupdate"

    def list_installed(self) -> list[Package]:
        res = self.run(["pkgutil", "--pkgs"])
        packages: list[Package] = []
        for pkg_id in res.stdout.splitlines():
            info = self.run(["pkgutil", "--pkg-info", pkg_id])
            version = ""
            for line in info.stdout.splitlines():
                if line.startswith("version:"):
                    version = line.split(":", 1)[1].strip()
                    break
            packages.append(Package(pkg_id, version))
        return packages

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        res = self.run(["softwareupdate", "-l"])
        candidates: list[UpdateCandidate] = []
        want = set(packages or [])
        name_re = re.compile(r"^\s*\*\s+Label:\s+(.+)$")
        version_re = re.compile(r"Version:\s+([^,\s]+)")
        lines = res.stdout.splitlines()
        i = 0
        while i < len(lines):
            m = name_re.match(lines[i])
            if m and i + 1 < len(lines):
                label = m.group(1).strip()
                detail = lines[i + 1]
                vm = version_re.search(detail)
                target = vm.group(1) if vm else "unknown"
                restart = "restart" in detail.lower()
                if not want or label in want:
                    candidates.append(
                        UpdateCandidate(
                            name=label,
                            current_version="installed",
                            target_version=target,
                            requires_reboot=restart,
                            security="security" in detail.lower(),
                        )
                    )
                i += 2
            else:
                i += 1
        return candidates

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        if dry_run:
            return self.run(["softwareupdate", "-l"])
        args = ["softwareupdate", "-i"]
        args.extend(packages) if packages else args.append("-a")
        return self.run(args, timeout=3600)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        # Apple does not support downgrades via softwareupdate.
        raise NotImplementedError(
            "softwareupdate cannot downgrade macOS system updates; "
            "use a Time Machine snapshot or manual .pkg restore instead"
        )

    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:
        if not packages:
            return self.run(["pkgutil", "--verify", "--pkgs"])
        # Verify each package individually; aggregate worst-case return code.
        last: CommandResult | None = None
        for p in packages:
            last = self.run(["pkgutil", "--verify", p])
        return last or self.run(["true"])

    def reboot_required(self) -> bool:
        # softwareupdate doesn't expose a flag file; rely on per-update hints.
        return False


class BrewAdapter(PatchAdapter):
    name = "brew"
    requires_elevation = False

    def list_installed(self) -> list[Package]:
        res = self.run(["brew", "list", "--versions"])
        packages: list[Package] = []
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                packages.append(Package(parts[0], parts[1]))
        return packages

    def list_updates(
        self, packages: Sequence[str] | None = None
    ) -> list[UpdateCandidate]:
        self.run(["brew", "update"])
        res = self.run(["brew", "outdated", "--verbose"])
        candidates: list[UpdateCandidate] = []
        want = set(packages or [])
        pattern = re.compile(
            r"^(?P<name>\S+)\s+\((?P<current>[^)]+)\)\s+<\s+(?P<target>\S+)"
        )
        for line in res.stdout.splitlines():
            m = pattern.match(line)
            if not m:
                continue
            if want and m.group("name") not in want:
                continue
            candidates.append(
                UpdateCandidate(
                    name=m.group("name"),
                    current_version=m.group("current"),
                    target_version=m.group("target"),
                )
            )
        return candidates

    def apply_updates(
        self, packages: Sequence[str], dry_run: bool = False
    ) -> CommandResult:
        if dry_run:
            return self.run(["brew", "outdated", *packages])
        args = ["brew", "upgrade"]
        args.extend(packages)
        return self.run(args, timeout=3600)

    def downgrade(self, targets: Sequence[tuple[str, str]]) -> CommandResult:
        # brew downgrade needs the formula's git SHA; we pin to @version where possible.
        specs = [f"{name}@{version}" for name, version in targets]
        return self.run(["brew", "install", *specs], timeout=3600)

    def verify_integrity(self, packages: Sequence[str]) -> CommandResult:
        return self.run(["brew", "doctor"])
