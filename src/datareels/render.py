"""Render request/result models and render error types.

The render module is the application-service boundary between the CLI and the
frame renderer/video encoder. It defines the validated inputs and outputs of a
render, the caller-facing errors, the frame-timeline builder, and the
orchestration that streams rendered frames to an encoder. Output publication is
kept behind a small internal helper so its safety policy remains independent of
renderer and encoder lifecycles.

A :class:`RenderRequest` is immutable. It validates the canonical dataset
shape, timing configuration, and theme, and derives ``frame_count`` exactly as
``duration_seconds * fps``. Output destination safety is checked before
rendering by :func:`validate_output_destination` and enforced atomically by
publication. A :class:`RenderResult` describes a successfully published video.
"""

import os
import stat
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, cast

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from datareels.charts.line_race import LineRaceRenderer
from datareels.charts.renderer import FrameRenderer
from datareels.encoder import VideoEncoder, VideoEncoderError
from datareels.encoder_factory import create_video_encoder
from datareels.interpolate import (
    FrameTimeline,
    FrameTimelineError,
    prepare_frame_data,
)
from datareels.path_safety import PathIdentityError, paths_identify_same_file
from datareels.preparation import CanonicalDataset
from datareels.theme import Theme, default_theme, get_theme_preset

MIN_DURATION_SECONDS: Final[int] = 1
MAX_DURATION_SECONDS: Final[int] = 60
MIN_FPS: Final[int] = 1
MAX_FPS: Final[int] = 60
MIN_FRAME_COUNT: Final[int] = 2
DEFAULT_DURATION_SECONDS: Final[int] = 10
DEFAULT_FPS: Final[int] = 30

_REQUIRED_DATASET_COLUMNS: Final[tuple[str, ...]] = (
    "timestamp",
    "series",
    "value",
)
_REQUEST_ERROR_PREFIX: Final[str] = "invalid render request"
_RESULT_ERROR_PREFIX: Final[str] = "invalid render result"


class RenderError(Exception):
    """Base error for failures that occur while producing a video."""


class RenderRequestError(RenderError, ValueError):
    """Raised when a render request's dataset, timing, or output is invalid."""


class OutputPublicationError(RenderError):
    """Raised when a completed video cannot be published to its destination."""


def _request_error(detail: str) -> RenderRequestError:
    return RenderRequestError(f"{_REQUEST_ERROR_PREFIX}: {detail}")


def _coerce_path(value: object, *, label: str) -> Path:
    """Return ``value`` as a non-empty Path or raise a request error."""

    if isinstance(value, bool) or not isinstance(value, (str, os.PathLike)):
        raise _request_error(f"{label} must be a filesystem path; got {value!r}")
    try:
        raw = os.fspath(value)
    except TypeError as exc:
        raise _request_error(
            f"{label} must be a filesystem path; got {value!r}"
        ) from exc
    if isinstance(raw, bytes) or not raw:
        raise _request_error(f"{label} must be a non-empty filesystem path")
    try:
        return Path(raw)
    except (OSError, TypeError, ValueError) as exc:
        raise _request_error(f"{label} is invalid: {value!r}: {exc}") from exc


def _coerce_optional_path(value: object, *, label: str) -> Path | None:
    if value is None:
        return None
    return _coerce_path(value, label=label)


def _validate_duration(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _request_error(
            f"duration_seconds must be an integer from "
            f"{MIN_DURATION_SECONDS} through {MAX_DURATION_SECONDS}; got {value!r}"
        )
    if not MIN_DURATION_SECONDS <= value <= MAX_DURATION_SECONDS:
        raise _request_error(
            f"duration_seconds must be from {MIN_DURATION_SECONDS} through "
            f"{MAX_DURATION_SECONDS} seconds inclusive; got {value!r}"
        )
    return value


def _validate_fps(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _request_error(
            f"fps must be an integer from {MIN_FPS} through {MAX_FPS}; got {value!r}"
        )
    if not MIN_FPS <= value <= MAX_FPS:
        raise _request_error(
            f"fps must be from {MIN_FPS} through {MAX_FPS} frames per second "
            f"inclusive; got {value!r}"
        )
    return value


def _validate_frame_count(frame_count: int, *, duration_seconds: int, fps: int) -> int:
    if frame_count < MIN_FRAME_COUNT:
        noun = "frame" if frame_count == 1 else "frames"
        raise _request_error(
            f"frame_count must be at least {MIN_FRAME_COUNT} frames; "
            f"duration_seconds={duration_seconds} and fps={fps} produce "
            f"{frame_count} {noun}"
        )
    return frame_count


def _validate_canonical_dataset(dataset: object) -> CanonicalDataset:
    """Validate the structural invariants of a Canonical_Dataset.

    Source validation remains the authority for CSV-derived datasets. This
    check prevents manually assembled or malformed DataFrames from reaching
    the timeline builder, where bad columns, naive timestamps, non-finite
    values, duplicate observations, or a missing time range would fail later
    and less clearly.
    """

    if not isinstance(dataset, pd.DataFrame):
        raise _request_error(
            "dataset must be a validated Canonical_Dataset "
            f"(pandas DataFrame); got {type(dataset).__name__}"
        )

    columns = tuple(dataset.columns)
    if columns != _REQUIRED_DATASET_COLUMNS:
        raise _request_error(
            "dataset must have columns "
            f"{list(_REQUIRED_DATASET_COLUMNS)!r} in order; "
            f"got {list(dataset.columns)!r}"
        )
    if dataset.empty:
        raise _request_error("dataset must contain at least one observation")

    timestamps = dataset["timestamp"]
    if str(timestamps.dtype) != "datetime64[ns, UTC]" or bool(timestamps.isna().any()):
        raise _request_error(
            "dataset timestamp column must contain timezone-aware UTC "
            "timestamps with nanosecond precision"
        )

    series = dataset["series"]
    if not bool(series.map(lambda value: isinstance(value, str) and bool(value)).all()):
        raise _request_error(
            "dataset series column must contain non-empty string identifiers"
        )

    values = dataset["value"]
    if not pd.api.types.is_numeric_dtype(values.dtype) or bool(values.isna().any()):
        raise _request_error("dataset value column must contain finite numbers")
    if not bool(np.isfinite(values.to_numpy()).all()):
        raise _request_error("dataset value column must contain finite numbers")

    if bool(dataset.duplicated(subset=["timestamp", "series"]).any()):
        raise _request_error(
            "dataset must not contain duplicate timestamp and series pairs"
        )

    if int(timestamps.nunique()) < 2:
        raise _request_error("dataset must contain at least two distinct timestamps")

    return cast(CanonicalDataset, dataset)


def _source_time_range(
    dataset: CanonicalDataset,
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Return the inclusive earliest/latest source timestamps.

    The dataset is only read. ``CanonicalDataset`` validation guarantees the
    timestamp column is non-empty, timezone-aware UTC, and contains at least
    two distinct values, so the returned range is non-degenerate.
    """

    timestamps = dataset["timestamp"]
    start = timestamps.min()
    end = timestamps.max()
    if not isinstance(start, pd.Timestamp) or not isinstance(end, pd.Timestamp):
        raise FrameTimelineError(
            "frame timeline requires a source time range with at least "
            "two distinct timestamps"
        )
    return start, end


def build_frame_timeline(
    dataset: CanonicalDataset,
    duration_seconds: int = DEFAULT_DURATION_SECONDS,
    fps: int = DEFAULT_FPS,
) -> FrameTimeline:
    """Build the inclusive frame timeline for a Canonical_Dataset.

    ``frame_count`` is exactly ``duration_seconds * fps``. Timestamps are
    distributed from the dataset's earliest through its latest timestamp
    inclusive, and the result is passed through :class:`FrameTimeline` so
    duplicate or non-increasing values remain caller-facing timing errors.

    Timing arguments are validated for direct callers as well as through
    :class:`RenderRequest`. The source dataset is never mutated.

    Raises:
        RenderRequestError: If duration, frame rate, frame count, or the
            dataset's canonical structure is invalid.
        FrameTimelineError: If the source range cannot hold ``frame_count``
            strictly increasing nanosecond timestamps.
    """

    duration_seconds = _validate_duration(duration_seconds)
    fps = _validate_fps(fps)
    frame_count = _validate_frame_count(
        duration_seconds * fps,
        duration_seconds=duration_seconds,
        fps=fps,
    )
    validated_dataset = _validate_canonical_dataset(dataset)
    start, end = _source_time_range(validated_dataset)

    span_ns = end.value - start.value
    if frame_count - 1 > span_ns:
        raise FrameTimelineError(
            f"frame timeline cannot represent {frame_count} strictly "
            f"increasing nanosecond timestamps from {start.isoformat()} "
            f"through {end.isoformat()}: the source range spans {span_ns} "
            "nanoseconds, so frame timestamps would repeat"
        )

    try:
        frame_index = pd.date_range(start=start, end=end, periods=frame_count)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FrameTimelineError(
            f"could not build frame timeline for {frame_count} frames from "
            f"{start.isoformat()} through {end.isoformat()}: {exc}"
        ) from exc

    # pandas computes interior samples with floating-point arithmetic, which
    # can lose nanosecond precision over very wide ranges. Never silently
    # return a timeline whose endpoints differ from the source range.
    if (
        len(frame_index) != frame_count
        or frame_index[0] != start
        or frame_index[-1] != end
    ):
        raise FrameTimelineError(
            f"could not build frame timeline for {frame_count} frames from "
            f"{start.isoformat()} through {end.isoformat()}: pandas could "
            "not preserve the source time range"
        )

    return FrameTimeline(frame_index)


def _resolve_theme(theme: Theme | str) -> Theme:
    if isinstance(theme, Theme):
        return theme
    if isinstance(theme, str):
        # ThemeNotFoundError is the theme module's caller-facing diagnostic.
        return get_theme_preset(theme)
    raise _request_error(
        f"theme must be a Theme or a registered preset name; got {theme!r}"
    )


def _ensure_distinct_paths(
    first: Path,
    second: Path,
    *,
    first_label: str,
    second_label: str,
) -> None:
    """Raise a request error when two output paths identify the same file."""

    try:
        same_file = paths_identify_same_file(first, second)
    except PathIdentityError as exc:
        raise _request_error(
            f"could not verify output safety for {first_label} and "
            f"{second_label}: {exc}"
        ) from exc
    if same_file:
        raise _request_error(
            f"{first_label} ({first}) must not identify the same file as "
            f"{second_label} ({second})"
        )


def validate_output_identity(
    *,
    output_path: str | os.PathLike[str],
    source_path: str | os.PathLike[str] | None = None,
    error_report_path: str | os.PathLike[str] | None = None,
) -> None:
    """Reject output paths that alias the source or each other.

    Render orchestration calls this before frame generation so a failed
    render cannot destroy the source CSV, and an error report cannot
    overwrite the output video. Paths are compared with the shared resolved
    path/``samefile`` semantics used by the error-report writer.

    Raises:
        RenderRequestError: If any pair of supplied paths identifies the same
            file, or if filesystem identity cannot be established.
    """

    output = _coerce_path(output_path, label="output_path")
    source = _coerce_optional_path(source_path, label="source_path")
    error_report = _coerce_optional_path(error_report_path, label="error_report_path")

    if source is not None:
        _ensure_distinct_paths(
            output,
            source,
            first_label="output_path",
            second_label="source_path",
        )
        if error_report is not None:
            _ensure_distinct_paths(
                error_report,
                source,
                first_label="error_report_path",
                second_label="source_path",
            )
    if error_report is not None:
        _ensure_distinct_paths(
            error_report,
            output,
            first_label="error_report_path",
            second_label="output_path",
        )


def validate_output_destination(request: RenderRequest) -> None:
    """Validate output safety before any timeline, renderer, or encoder work.

    The output must not alias the source CSV or error-report destination, its
    parent must be an existing writable directory, and a pre-existing output
    is rejected unless the request explicitly allows overwrite. The overwrite
    policy is re-checked atomically during publication because the destination
    can appear while frames are being rendered.

    Args:
        request: The validated render request to preflight.

    Raises:
        TypeError: If ``request`` is not a :class:`RenderRequest`.
        RenderRequestError: If output identity validation fails.
        OutputPublicationError: If the output parent is unavailable or the
            destination already exists without explicit overwrite.
    """

    if not isinstance(request, RenderRequest):
        raise TypeError(f"request must be a RenderRequest; got {request!r}")

    output_path = Path(request.output_path)
    validate_output_identity(
        output_path=output_path,
        source_path=request.source_path,
        error_report_path=request.error_report_path,
    )
    _validate_output_parent(output_path)

    if not request.overwrite and _output_entry_exists(output_path):
        raise OutputPublicationError(
            f"output video {output_path} already exists; pass --overwrite to replace it"
        )


def _validate_output_parent(output_path: Path) -> None:
    """Require an existing writable directory for the output and temp file."""

    parent = output_path.parent
    try:
        parent_stat = os.stat(parent)
    except FileNotFoundError as exc:
        raise OutputPublicationError(
            f"output parent directory does not exist: {parent}"
        ) from exc
    except (OSError, ValueError) as exc:
        raise OutputPublicationError(
            f"could not inspect output parent directory {parent}: {exc}"
        ) from exc

    if not stat.S_ISDIR(parent_stat.st_mode):
        raise OutputPublicationError(f"output parent is not a directory: {parent}")
    if not os.access(parent, os.W_OK | os.X_OK):
        raise OutputPublicationError(
            f"output parent directory is not writable: {parent}"
        )


def _output_entry_exists(path: Path) -> bool:
    """Return whether a directory entry exists, including a broken symlink."""

    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as exc:
        raise OutputPublicationError(
            f"could not inspect output video {path}: {exc}"
        ) from exc
    return True


@dataclass(frozen=True, slots=True)
class RenderRequest:
    """A validated request to render one Canonical_Dataset to an MP4.

    ``frame_count`` is derived as ``duration_seconds * fps`` and is always at
    least two. ``theme`` accepts a :class:`~datareels.theme.Theme` or a
    registered preset name; the CLI resolves preset names before constructing
    the request, while this convenience keeps the Python API equivalent.

    Output identity and destination preflight are validated by
    :func:`validate_output_destination` before rendering, while existence and
    overwrite policy are enforced again atomically during publication.
    """

    dataset: CanonicalDataset = field(compare=False)
    output_path: str | os.PathLike[str]
    source_path: str | os.PathLike[str] | None = None
    error_report_path: str | os.PathLike[str] | None = None
    theme: Theme | str = field(default_factory=default_theme)
    title: str | None = None
    duration_seconds: int = DEFAULT_DURATION_SECONDS
    fps: int = DEFAULT_FPS
    overwrite: bool = False
    frame_count: int = field(init=False)

    def __post_init__(self) -> None:
        dataset = _validate_canonical_dataset(self.dataset)
        output_path = _coerce_path(self.output_path, label="output_path")
        source_path = _coerce_optional_path(self.source_path, label="source_path")
        error_report_path = _coerce_optional_path(
            self.error_report_path, label="error_report_path"
        )
        theme = _resolve_theme(self.theme)

        if self.title is not None and not isinstance(self.title, str):
            raise _request_error(f"title must be a string or None; got {self.title!r}")
        if not isinstance(self.overwrite, bool):
            raise _request_error(f"overwrite must be a boolean; got {self.overwrite!r}")

        duration_seconds = _validate_duration(self.duration_seconds)
        fps = _validate_fps(self.fps)
        frame_count = _validate_frame_count(
            duration_seconds * fps,
            duration_seconds=duration_seconds,
            fps=fps,
        )

        object.__setattr__(self, "dataset", dataset)
        object.__setattr__(self, "output_path", output_path)
        object.__setattr__(self, "source_path", source_path)
        object.__setattr__(self, "error_report_path", error_report_path)
        object.__setattr__(self, "theme", theme)
        object.__setattr__(self, "duration_seconds", duration_seconds)
        object.__setattr__(self, "fps", fps)
        object.__setattr__(self, "frame_count", frame_count)

    @property
    def duration(self) -> int:
        """Return the configured duration in seconds."""

        return self.duration_seconds

    @property
    def frame_rate(self) -> int:
        """Return the configured frame rate in frames per second."""

        return self.fps


@dataclass(frozen=True, slots=True)
class RenderResult:
    """The published output and timing of a successful render."""

    output_path: str | os.PathLike[str]
    width: int
    height: int
    frame_count: int
    fps: int
    duration: int

    def __post_init__(self) -> None:
        output_path = _coerce_path(self.output_path, label="output_path")
        for label, value in (("width", self.width), ("height", self.height)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(
                    f"{_RESULT_ERROR_PREFIX}: {label} must be a positive even "
                    f"integer; got {value!r}"
                )
            if value <= 0 or value % 2 != 0:
                raise ValueError(
                    f"{_RESULT_ERROR_PREFIX}: {label} must be a positive even "
                    f"integer; got {value!r}"
                )

        if isinstance(self.fps, bool) or not isinstance(self.fps, int):
            raise ValueError(
                f"{_RESULT_ERROR_PREFIX}: fps must be an integer from "
                f"{MIN_FPS} through {MAX_FPS}; got {self.fps!r}"
            )
        if not MIN_FPS <= self.fps <= MAX_FPS:
            raise ValueError(
                f"{_RESULT_ERROR_PREFIX}: fps must be from {MIN_FPS} through "
                f"{MAX_FPS} frames per second inclusive; got {self.fps!r}"
            )

        if isinstance(self.duration, bool) or not isinstance(self.duration, int):
            raise ValueError(
                f"{_RESULT_ERROR_PREFIX}: duration must be an integer from "
                f"{MIN_DURATION_SECONDS} through {MAX_DURATION_SECONDS}; "
                f"got {self.duration!r}"
            )
        if not MIN_DURATION_SECONDS <= self.duration <= MAX_DURATION_SECONDS:
            raise ValueError(
                f"{_RESULT_ERROR_PREFIX}: duration must be from "
                f"{MIN_DURATION_SECONDS} through {MAX_DURATION_SECONDS} "
                f"seconds inclusive; got {self.duration!r}"
            )

        expected_frame_count = self.duration * self.fps
        if self.frame_count != expected_frame_count:
            raise ValueError(
                f"{_RESULT_ERROR_PREFIX}: frame_count must equal "
                f"duration * fps ({expected_frame_count}); "
                f"got {self.frame_count!r}"
            )
        if self.frame_count < MIN_FRAME_COUNT:
            raise ValueError(
                f"{_RESULT_ERROR_PREFIX}: frame_count must be at least "
                f"{MIN_FRAME_COUNT}; got {self.frame_count!r}"
            )

        object.__setattr__(self, "output_path", output_path)

    @property
    def duration_seconds(self) -> int:
        """Return the configured duration in seconds."""

        return self.duration

    @property
    def frame_rate(self) -> int:
        """Return the configured frame rate in frames per second."""

        return self.fps


# Convenient alias for callers that name the result rather than the action.
build_timeline = build_frame_timeline


def _remove_temporary_output(path: Path) -> None:
    """Remove a temporary render file without masking the active result."""

    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _create_temporary_output(output_path: Path) -> Path:
    """Reserve a unique sibling path for an in-progress MP4 encode.

    ``mkstemp`` creates the file so the name cannot be claimed by another
    process. The descriptor and placeholder are then closed and removed so
    the encoder can create the media itself. The returned path is in the
    output's parent directory, which keeps eventual publication on one
    filesystem.

    Raises:
        OutputPublicationError: If the output parent is unavailable or the
            temporary sibling cannot be reserved.
    """

    parent = output_path.parent
    try:
        descriptor, raw_path = tempfile.mkstemp(
            prefix=f".{output_path.name}.",
            suffix=".mp4",
            dir=parent,
        )
    except OSError as exc:
        raise OutputPublicationError(
            f"could not create a temporary video in {parent}: {exc}"
        ) from exc

    temporary_path = Path(raw_path)
    try:
        os.close(descriptor)
    except OSError as exc:
        _remove_temporary_output(temporary_path)
        raise OutputPublicationError(
            f"could not prepare temporary video output {temporary_path}: {exc}"
        ) from exc

    try:
        temporary_path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        _remove_temporary_output(temporary_path)
        raise OutputPublicationError(
            f"could not prepare temporary video output {temporary_path}: {exc}"
        ) from exc
    return temporary_path


def _publish_output(temporary_path: Path, request: RenderRequest) -> Path:
    """Publish a completed temporary MP4 without exposing partial output.

    Without explicit overwrite, a same-directory hard link publishes the
    completed inode atomically and fails with ``FileExistsError`` if the
    destination appeared during rendering. With overwrite, ``os.replace``
    atomically substitutes the completed video only after encoding succeeds.
    The caller removes the temporary path on every failure path.

    Raises:
        OutputPublicationError: If publication would replace an existing
            destination without overwrite, or the filesystem cannot publish
            the completed video.
    """

    output_path = Path(request.output_path)

    if request.overwrite:
        try:
            os.replace(temporary_path, output_path)
        except (OSError, ValueError) as exc:
            raise OutputPublicationError(
                f"could not publish rendered video to {output_path}: {exc}"
            ) from exc
        return output_path

    try:
        os.link(temporary_path, output_path)
    except FileExistsError as exc:
        raise OutputPublicationError(
            f"could not publish rendered video to {output_path}: "
            "destination appeared during rendering and already exists; "
            "refusing to replace it"
        ) from exc
    except (OSError, ValueError) as exc:
        raise OutputPublicationError(
            f"could not publish rendered video to {output_path}: {exc}"
        ) from exc

    # The hard link now owns the completed inode at the destination, so the
    # temporary name can be removed without affecting the published video.
    _remove_temporary_output(temporary_path)
    return output_path


def _close_quietly(resource: FrameRenderer | VideoEncoder) -> None:
    """Close a renderer or encoder without masking the render outcome."""

    try:
        resource.close()
    except Exception:
        pass


def _rendered_frames(
    renderer: FrameRenderer,
    frame_count: int,
) -> Iterator[bytes]:
    """Yield at most ``frame_count`` frames, wrapping renderer failures.

    The encoder consumes this iterator lazily, so frames are still produced
    and encoded one at a time. A renderer exception is distinguished from an
    encoder failure and carries its original cause.
    """

    frame_index = 0
    try:
        frame_iterator = iter(renderer.frames())
        while frame_index < frame_count:
            try:
                frame = next(frame_iterator)
            except StopIteration:
                return
            yield frame
            frame_index += 1
    except RenderError:
        raise
    except Exception as exc:
        raise RenderError(f"could not render frame {frame_index}: {exc}") from exc


def render_video(
    request: RenderRequest,
    encoder: VideoEncoder | None = None,
) -> RenderResult:
    """Render a validated request to one MP4 and return its published details.

    Frame timing and frame-data preparation run before any encoder starts.
    The renderer and the injected or factory-created encoder are closed on
    every path, and an incomplete temporary MP4 is removed when rendering,
    encoding, or publication fails.

    Args:
        request: Validated dataset, timing, theme, and output configuration.
        encoder: Optional encoder implementation. The default FFmpeg-backed
            encoder is created by :func:`create_video_encoder` when omitted.

    Returns:
        The published output path and its dimensions and timing.

    Raises:
        RenderRequestError: If the request was not constructed correctly.
        FrameTimelineError: If the source range cannot hold the frame
            timeline.
        RenderError: If the line-race renderer cannot produce frames.
        VideoEncoderError: If the encoder cannot consume the frame stream or
            produce the temporary video.
        OutputPublicationError: If temporary or final output cannot be
            published.
    """

    if not isinstance(request, RenderRequest):
        raise TypeError(f"request must be a RenderRequest; got {request!r}")

    theme = request.theme
    if not isinstance(theme, Theme):
        raise _request_error("theme must be a resolved Theme before rendering")

    # Reject unsafe or colliding destinations before constructing the
    # timeline, creating a renderer, reserving a temp file, or invoking an
    # encoder. The destination is checked again atomically at publication.
    validate_output_destination(request)

    timeline = build_frame_timeline(
        request.dataset,
        duration_seconds=request.duration_seconds,
        fps=request.fps,
    )
    frame_data = prepare_frame_data(request.dataset, timeline)

    renderer: FrameRenderer | None = None
    active_encoder = encoder
    temporary_path: Path | None = None
    published = False

    try:
        try:
            renderer = LineRaceRenderer(
                frame_data=frame_data,
                theme=theme,
                title=request.title,
            )
        except RenderError:
            raise
        except Exception as exc:
            raise RenderError(
                f"could not initialize the line-race renderer: {exc}"
            ) from exc

        if active_encoder is None:
            active_encoder = create_video_encoder()

        temporary_path = _create_temporary_output(Path(request.output_path))
        try:
            active_encoder.encode(
                _rendered_frames(renderer, request.frame_count),
                frame_count=request.frame_count,
                fps=request.fps,
                width=theme.width,
                height=theme.height,
                destination=temporary_path,
            )
        except RenderError, VideoEncoderError:
            raise
        except Exception as exc:
            raise VideoEncoderError(f"video encoder failed: {exc}") from exc

        published_path = _publish_output(temporary_path, request)
        published = True
        return RenderResult(
            output_path=published_path,
            width=theme.width,
            height=theme.height,
            frame_count=request.frame_count,
            fps=request.fps,
            duration=request.duration_seconds,
        )
    finally:
        if renderer is not None:
            _close_quietly(renderer)
        if active_encoder is not None:
            _close_quietly(active_encoder)
        if temporary_path is not None and not published:
            _remove_temporary_output(temporary_path)


__all__ = [
    "DEFAULT_DURATION_SECONDS",
    "DEFAULT_FPS",
    "MAX_DURATION_SECONDS",
    "MAX_FPS",
    "MIN_DURATION_SECONDS",
    "MIN_FPS",
    "MIN_FRAME_COUNT",
    "FrameTimelineError",
    "OutputPublicationError",
    "RenderError",
    "RenderRequest",
    "RenderRequestError",
    "RenderResult",
    "build_frame_timeline",
    "build_timeline",
    "render_video",
    "validate_output_destination",
    "validate_output_identity",
]
