"""Default video-encoder selection.

The factory is the only module that chooses a concrete encoder adapter for
application callers. The adapter is imported lazily so encoder protocol and
error consumers do not require FFmpeg or the adapter module at import time.
``FFMPEG_BINARY`` is treated as a single executable path, never as a shell
command line.
"""

import os
from collections.abc import Callable
from importlib import import_module
from typing import Final, cast

from datareels.encoder import VideoEncoder

FFMPEG_BINARY_ENV_VAR: Final[str] = "FFMPEG_BINARY"
DEFAULT_FFMPEG_BINARY: Final[str] = "ffmpeg"
_FFMPEG_ADAPTER_MODULE: Final[str] = "datareels.ffmpeg_encoder"


def resolve_ffmpeg_binary() -> str:
    """Return the FFmpeg executable path selected for this invocation.

    The environment is read at call time so tests and long-lived processes can
    change it without reloading this module. A configured value is returned
    verbatim: it is one executable path and is never split into arguments.
    When ``FFMPEG_BINARY`` is unset, ``"ffmpeg"`` is resolved through ``PATH``
    by the operating system when the adapter starts it.
    """

    return os.environ.get(FFMPEG_BINARY_ENV_VAR, DEFAULT_FFMPEG_BINARY)


def create_video_encoder() -> VideoEncoder:
    """Create the default FFmpeg-backed :class:`VideoEncoder`.

    Returns:
        A new encoder using :func:`resolve_ffmpeg_binary` as its executable.

    Raises:
        ImportError: If the FFmpeg adapter module is not installed. Adapter
            import failures caused by the adapter's own dependencies are not
            hidden by this lazy-loading boundary.
        VideoEncoderError: If the adapter cannot be constructed.
    """

    try:
        adapter_module = import_module(_FFMPEG_ADAPTER_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != _FFMPEG_ADAPTER_MODULE:
            raise
        raise ImportError(
            "the default FFmpeg encoder adapter is unavailable: "
            f"could not import {_FFMPEG_ADAPTER_MODULE}"
        ) from exc

    try:
        encoder_type = cast(
            Callable[[str], VideoEncoder],
            adapter_module.FFmpegVideoEncoder,
        )
    except AttributeError as exc:
        raise ImportError(
            "the default FFmpeg encoder adapter is unavailable: "
            f"{_FFMPEG_ADAPTER_MODULE} does not define FFmpegVideoEncoder"
        ) from exc

    return encoder_type(resolve_ffmpeg_binary())


__all__ = [
    "DEFAULT_FFMPEG_BINARY",
    "FFMPEG_BINARY_ENV_VAR",
    "create_video_encoder",
    "resolve_ffmpeg_binary",
]
