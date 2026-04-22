from __future__ import annotations

import pytest

from patching.platform_info import detect_platform


def _which_factory(available: set[str]):
    def which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in available else None

    return which


def test_detect_linux_prefers_apt_over_dnf():
    info = detect_platform(system="Linux", which=_which_factory({"apt", "dnf", "yum"}))
    assert info.os == "linux"
    assert info.package_manager == "apt"


def test_detect_linux_falls_back_through_priority():
    info = detect_platform(system="Linux", which=_which_factory({"pacman"}))
    assert info.package_manager == "pacman"


def test_detect_linux_raises_when_nothing_found():
    with pytest.raises(RuntimeError, match="no supported Linux package manager"):
        detect_platform(system="Linux", which=_which_factory(set()))


def test_detect_macos_picks_softwareupdate_and_sees_brew():
    info = detect_platform(system="Darwin", which=_which_factory({"brew"}))
    assert info.os == "macos"
    assert info.package_manager == "softwareupdate"
    assert info.extras == ("brew",)
    assert info.supports("brew")


def test_detect_macos_without_brew_has_no_extras():
    info = detect_platform(system="Darwin", which=_which_factory(set()))
    assert info.extras == ()


def test_detect_windows_prefers_winget():
    info = detect_platform(
        system="Windows", which=_which_factory({"winget", "powershell"})
    )
    assert info.package_manager == "winget"


def test_detect_windows_falls_back_to_psw():
    info = detect_platform(system="Windows", which=_which_factory({"powershell"}))
    assert info.package_manager == "psw"


def test_detect_unsupported_os():
    with pytest.raises(RuntimeError, match="unsupported operating system"):
        detect_platform(system="Plan9", which=_which_factory(set()))
