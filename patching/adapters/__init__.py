"""Adapter registry and factory."""

from __future__ import annotations

from patching.errors import AdapterNotFoundError
from patching.platform_info import PlatformInfo, detect_platform
from patching.adapters.base import PatchAdapter
from patching.adapters.linux import AptAdapter, DnfAdapter, YumAdapter, ZypperAdapter, PacmanAdapter
from patching.adapters.macos import SoftwareUpdateAdapter, BrewAdapter
from patching.adapters.windows import WingetAdapter, PSWindowsUpdateAdapter


_REGISTRY: dict[str, type[PatchAdapter]] = {
    "apt": AptAdapter,
    "dnf": DnfAdapter,
    "yum": YumAdapter,
    "zypper": ZypperAdapter,
    "pacman": PacmanAdapter,
    "softwareupdate": SoftwareUpdateAdapter,
    "brew": BrewAdapter,
    "winget": WingetAdapter,
    "psw": PSWindowsUpdateAdapter,
}


def get_adapter(
    platform: PlatformInfo | None = None, override: str | None = None, **kwargs
) -> PatchAdapter:
    """Return an adapter for the current (or specified) platform.

    `override` forces a particular adapter name, useful for tests.
    """
    key = override or (platform or detect_platform()).package_manager
    try:
        cls = _REGISTRY[key]
    except KeyError as exc:
        raise AdapterNotFoundError(f"no adapter registered for {key!r}") from exc
    return cls(**kwargs)


__all__ = ["get_adapter", "PatchAdapter"]
