"""Resolved-path and file-identity checks for output destinations.

This module is intentionally limited to the standard library so error
reporting, video output, and future adapters can share identical collision
semantics without importing one another or rendering dependencies.
"""

import os
from pathlib import Path


class PathIdentityError(Exception):
    """Raised when the filesystem cannot establish destination identity."""


def paths_identify_same_file(
    source: str | os.PathLike[str],
    destination: str | os.PathLike[str],
) -> bool:
    """Return whether ``source`` and ``destination`` identify the same file.

    Resolved paths are compared first, then :func:`os.path.samefile` detects
    hard-link, symbolic-link, and platform-specific aliases. A destination
    that does not exist is not the same file.

    Raises:
        PathIdentityError: If path resolution or the identity check fails.
    """

    source_path = Path(source)
    destination_path = Path(destination)

    try:
        if source_path.resolve() == destination_path.resolve():
            return True
    except (OSError, RuntimeError, ValueError) as exc:
        raise PathIdentityError(str(exc)) from exc

    try:
        return os.path.samefile(source_path, destination_path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise PathIdentityError(str(exc)) from exc
