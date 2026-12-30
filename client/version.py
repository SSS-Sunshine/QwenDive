"""Single source of truth for QwenDive client version & semver comparison."""
from __future__ import annotations

import re

APP_VERSION = "0.6.7"


def parse_version(version: str) -> tuple[int, ...]:
    """Parse a version tag like 'v0.6.0' or '0.6.1-beta' into a comparable integer tuple."""
    raw = (version or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", raw)[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def is_newer_version(remote_version: str, local_version: str = APP_VERSION) -> bool:
    """Return True strictly when `remote_version` is greater than `local_version`."""
    if not (remote_version or "").strip():
        return False
    return parse_version(remote_version) > parse_version(local_version)
