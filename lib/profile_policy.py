"""Shared policy for bounded child profiles and one Auto start setting."""
from __future__ import annotations

MAX_PROFILES_PER_APP = 4


def profile_auto_start(profile: dict, app_auto_start: bool = False) -> bool:
    """An explicit child flag overrides its parent; missing means inherit."""
    return bool(profile.get("auto_start", app_auto_start))


def newest_profiles(profiles: list) -> list:
    """Keep the newest four profiles, preserving insertion order (FIFO)."""
    if not isinstance(profiles, list):
        return []
    return profiles[-MAX_PROFILES_PER_APP:]
