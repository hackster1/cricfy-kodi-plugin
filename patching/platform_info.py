"""Platform and package-manager detection.

Detection priority per OS:
- Linux: apt > dnf > yum > zypper > pacman (first one found wins).
- macOS: always 'softwareupdate' with optional 'brew' co-manager.
- Windows: winget > psw (PSWindowsUpdate PowerShell module).
"""

from __future__ import annotations

import platform
import shutil
from dataclasses import dataclass
from typing import Literal


OS = Literal["linux", "macos", "windows"]
LINUX_PMS = ("apt", "dnf", "yum", "zypper", "pacman")
MACOS_PMS = ("softwareupdate", "brew")
WINDOWS_PMS = ("winget", "psw")


@dataclass(frozen=True)
class PlatformInfo:
    os: OS
    release: str
    package_manager: str
    extras: tuple[str, ...] = ()

    def supports(self, pm: str) -> bool:
        return self.package_manager == pm or pm in self.extras


def _detect_linux_pm(which=shutil.which) -> str:
    for pm in LINUX_PMS:
        if which(pm):
            return pm
    raise RuntimeError(
        f"no supported Linux package manager found (looked for: {', '.join(LINUX_PMS)})"
    )


def _detect_macos_extras(which=shutil.which) -> tuple[str, ...]:
    extras: list[str] = []
    if which("brew"):
        extras.append("brew")
    return tuple(extras)


def _detect_windows_pm(which=shutil.which) -> str:
    if which("winget") or which("winget.exe"):
        return "winget"
    if which("powershell") or which("pwsh"):
        return "psw"
    raise RuntimeError("neither winget nor PowerShell was found on PATH")


def detect_platform(system: str | None = None, which=shutil.which) -> PlatformInfo:
    """Detect the current OS and primary package manager.

    The `which` callable is injectable for tests.
    """
    system = (system or platform.system()).lower()
    release = platform.release()

    if system == "linux":
        return PlatformInfo("linux", release, _detect_linux_pm(which))
    if system == "darwin":
        return PlatformInfo(
            "macos", release, "softwareupdate", _detect_macos_extras(which)
        )
    if system == "windows":
        return PlatformInfo("windows", release, _detect_windows_pm(which))
    raise RuntimeError(f"unsupported operating system: {system!r}")
