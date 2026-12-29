"""Shared session labels and timestamps for discovery, indexing and accounting."""

import math
from datetime import datetime
from pathlib import PureWindowsPath


def project_name(path):
    p = PureWindowsPath(str(path or "").removeprefix("\\\\?\\"))
    parts = p.parts
    for i, part in enumerate(parts):
        if (
            part.lower() == ".claude"
            and i > 0
            and i + 1 < len(parts)
            and parts[i + 1].lower() == "worktrees"
        ):
            return parts[i - 1]
    return p.name or "Unassigned"


def timestamp(v):
    try:
        if isinstance(v, (int, float)):
            if not math.isfinite(v):
                return 0
            return float(v) / 1000 if v > 10**11 else float(v)
        return datetime.fromisoformat(str(v)).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return 0
