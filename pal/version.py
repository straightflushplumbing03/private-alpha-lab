"""Software version and git revision capture.

Every experiment records the software version and, when available, the git
commit that produced it. This is what makes a result reproducible: a reviewer
can check out the exact revision and re-run the experiment.
"""
from __future__ import annotations

import functools
import subprocess
from pathlib import Path

SOFTWARE_VERSION = "0.2.0"

_ROOT = Path(__file__).resolve().parent.parent


@functools.lru_cache(maxsize=1)
def git_commit() -> str:
    """Return the current git commit SHA, or ``"unknown"`` outside a repo.

    ``PAL_GIT_COMMIT`` overrides detection (useful for containers and CI).
    """
    import os

    override = os.environ.get("PAL_GIT_COMMIT")
    if override:
        return override
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=_ROOT,
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def software_version() -> str:
    return SOFTWARE_VERSION
