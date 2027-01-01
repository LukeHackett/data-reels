from collections.abc import Callable, Iterable, Iterator
from dataclasses import FrozenInstanceError
from os import PathLike
from pathlib import Path
from typing import Any, ClassVar, cast

import pandas as pd  # type: ignore[import-untyped]
import pytest

from datareels import render as render_module
from datareels.charts.line_race import LineRaceRenderer
from datareels.encoder import VideoEncoderError, VideoEncodingError
from datareels.interpolate import (
    FrameDataset,
    FrameTimeline,
    FrameTimelineError,
    prepare_frame_data,
)
from datareels.preparation import CanonicalDataset
from datareels.render import (
    DEFAULT_DURATION_SECONDS,
    DEFAULT_FPS,
    OutputPublicationError,
    RenderError,
    RenderRequest,
    RenderRequestError,
    RenderResult,
    build_frame_timeline,
    render_video,
    validate_output_identity,
)
from datareels.theme import (
    TEST_PRESET_NAME,
    VERTICAL_PRESET_NAME,
    Theme,
    ThemeNotFoundError,
)


def make_dataset(
    *observations: tuple[str, str, float],
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp": pd.Series(
                [pd.Timestamp(timestamp, tz="UTC") for timestamp, _, _ in observations],
                dtype="datetime64[ns, UTC]",
            ),
            "series": pd.Series(
                [series for _, series, _ in observations],
                dtype=str,
            ),
            "value": pd.Series(
                [value for _, _, value in observations],
                dtype="float64",
            ),
        },
        columns=["timestamp", "series", "value"],
    )


def valid_dataset() -> pd.DataFrame:
    return make_dataset(
        ("2024-01-01", "A", 1.0),
        ("2024-01-02", "A", 2.0),
    )


def make_request(tmp_path: Path, **overrides: object) -> RenderRequest:
    arguments: dict[str, object] = {
        "dataset": valid_dataset(),
        "output_path": tmp_path / "output.mp4",
    }
    arguments.update(overrides)
    return RenderRequest(**arguments)  # type: ignore[arg-type]


def test_defaults_are_ten_seconds_at_thirty_fps(tmp_path: Path) -> None:
    request = make_request(tmp_path)

    assert request.duration_seconds == DEFAULT_DURATION_SECONDS == 10
    assert request.fps == DEFAULT_FPS == 30
    assert request.frame_count == 300
    assert request.overwrite is False
    assert request.title is None
    assert request.source_path is None
    assert request.error_report_path is None
    assert isinstance(request.theme, Theme)
    assert request.theme is not None
    assert (request.theme.width, request.theme.height) == (1080, 1920)


def test_frame_count_is_exactly_duration_times_fps(tmp_path: Path) -> None:
    request = make_request(tmp_path, duration_seconds=3, fps=24)

    assert request.frame_count == 72
    assert request.duration == 3
    assert request.frame_rate == 24


@pytest.mark.parametrize(
    ("duration_seconds", "fps", "frame_count"),
    [
        (1, 2, 2),
        (1, 60, 60),
        (60, 1, 60),
        (60, 60, 3600),
    ],
)
def test_timing_bounds_are_inclusive(
    tmp_path: Path,
    duration_seconds: int,
    fps: int,
    frame_count: int,
) -> None:
    request = make_request(
        tmp_path,
        duration_seconds=duration_seconds,
        fps=fps,
    )

    assert request.frame_count == frame_count


@pytest.mark.parametrize("duration_seconds", [0, -1, 61, 1.5, True, "10"])
def test_invalid_duration_is_rejected(
    tmp_path: Path,
    duration_seconds: object,
) -> None:
    with pytest.raises(RenderRequestError, match="duration_seconds"):
        make_request(tmp_path, duration_seconds=duration_seconds)


@pytest.mark.parametrize("fps", [0, -1, 61, 29.97, False, "30"])
def test_invalid_fps_is_rejected(tmp_path: Path, fps: object) -> None:
    with pytest.raises(RenderRequestError, match="fps"):
        make_request(tmp_path, fps=fps)


def test_single_frame_timing_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RenderRequestError, match="frame_count"):
        make_request(tmp_path, duration_seconds=1, fps=1)


def test_request_is_frozen(tmp_path: Path) -> None:
    request = make_request(tmp_path)

    with pytest.raises(FrozenInstanceError):
        request.fps = 24  # type: ignore[misc]


def test_theme_preset_name_is_resolved(tmp_path: Path) -> None:
    request = make_request(tmp_path, theme=TEST_PRESET_NAME)

    assert isinstance(request.theme, Theme)
    assert (request.theme.width, request.theme.height) == (180, 320)


def test_explicit_theme_is_preserved(tmp_path: Path) -> None:
    theme = Theme.from_preset(VERTICAL_PRESET_NAME)

    request = make_request(tmp_path, theme=theme)

    assert request.theme is theme


def test_unknown_theme_preset_uses_theme_error(tmp_path: Path) -> None:
    with pytest.raises(ThemeNotFoundError, match="missing"):
        make_request(tmp_path, theme="missing")


def test_invalid_theme_type_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RenderRequestError, match="theme"):
        make_request(tmp_path, theme=123)


def test_title_and_overwrite_are_validated(tmp_path: Path) -> None:
    request = make_request(tmp_path, title="Race", overwrite=True)
    assert request.title == "Race"
    assert request.overwrite is True

    with pytest.raises(RenderRequestError, match="title"):
        make_request(tmp_path, title=42)
    with pytest.raises(RenderRequestError, match="overwrite"):
        make_request(tmp_path, overwrite="yes")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("output_path", ""),
        ("output_path", None),
        ("source_path", ""),
        ("error_report_path", ""),
    ],
)
def test_paths_must_be_non_empty_path_values(
    tmp_path: Path,
    field: str,
    value: object,
) -> None:
    with pytest.raises(RenderRequestError, match=field):
        make_request(tmp_path, **{field: value})


def test_paths_are_normalised_to_pathlib(tmp_path: Path) -> None:
    output = tmp_path / "output.mp4"
    source = tmp_path / "source.csv"
    error_report = tmp_path / "errors.csv"

    request = make_request(
        tmp_path,
        output_path=str(output),
        source_path=str(source),
        error_report_path=str(error_report),
    )

    assert request.output_path == output
    assert request.source_path == source
    assert request.error_report_path == error_report


def test_output_must_not_identify_source(tmp_path: Path) -> None:
    shared = tmp_path / "shared.csv"

    with pytest.raises(RenderRequestError, match="source_path"):
        validate_output_identity(output_path=shared, source_path=shared)


def test_error_report_must_not_identify_output_or_source(tmp_path: Path) -> None:
    shared = tmp_path / "shared.csv"

    with pytest.raises(RenderRequestError, match="error_report_path"):
        validate_output_identity(
            output_path=shared,
            error_report_path=shared,
        )
    with pytest.raises(RenderRequestError, match="error_report_path"):
        validate_output_identity(
            output_path=tmp_path / "output.mp4",
            source_path=shared,
            error_report_path=shared,
        )


def test_distinct_output_paths_are_accepted(tmp_path: Path) -> None:
    validate_output_identity(
        output_path=tmp_path / "output.mp4",
        source_path=tmp_path / "source.csv",
        error_report_path=tmp_path / "errors.csv",
    )


def test_non_dataframe_dataset_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RenderRequestError, match="dataset"):
        make_request(tmp_path, dataset=[("2024-01-01", "A", 1.0)])


def test_dataset_columns_are_required_in_canonical_order(tmp_path: Path) -> None:
    dataset = valid_dataset().loc[:, ["series", "timestamp", "value"]]

    with pytest.raises(RenderRequestError, match="columns"):
        make_request(tmp_path, dataset=dataset)


def test_empty_dataset_is_rejected(tmp_path: Path) -> None:
    dataset = valid_dataset().iloc[0:0]

    with pytest.raises(RenderRequestError, match="at least one observation"):
        make_request(tmp_path, dataset=dataset)


def test_naive_dataset_timestamps_are_rejected(tmp_path: Path) -> None:
    dataset = pd.DataFrame(
        {
            "timestamp": pd.Series(
                [pd.Timestamp("2024-01-01"), pd.Timestamp("2024-01-02")],
                dtype="datetime64[ns]",
            ),
            "series": pd.Series(["A", "A"], dtype=str),
            "value": pd.Series([1.0, 2.0], dtype="float64"),
        },
        columns=["timestamp", "series", "value"],
    )

    with pytest.raises(RenderRequestError, match="UTC"):
        make_request(tmp_path, dataset=dataset)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_dataset_values_are_rejected(
    tmp_path: Path,
    value: float,
) -> None:
    dataset = make_dataset(
        ("2024-01-01", "A", 1.0),
        ("2024-01-02", "A", value),
    )

    with pytest.raises(RenderRequestError, match="finite"):
        make_request(tmp_path, dataset=dataset)


def test_duplicate_observations_are_rejected(tmp_path: Path) -> None:
    dataset = make_dataset(
        ("2024-01-01", "A", 1.0),
        ("2024-01-01", "A", 2.0),
        ("2024-01-02", "A", 3.0),
    )

    with pytest.raises(RenderRequestError, match="duplicate"):
        make_request(tmp_path, dataset=dataset)


def test_single_timestamp_dataset_is_rejected(tmp_path: Path) -> None:
    dataset = make_dataset(
        ("2024-01-01", "A", 1.0),
        ("2024-01-01", "B", 2.0),
    )

    with pytest.raises(RenderRequestError, match="two distinct timestamps"):
        make_request(tmp_path, dataset=dataset)


def test_render_result_exposes_published_video_details(tmp_path: Path) -> None:
    output = tmp_path / "output.mp4"

    result = RenderResult(
        output_path=output,
        width=180,
        height=320,
        frame_count=60,
        fps=30,
        duration=2,
    )

    assert result.output_path == output
    assert (result.width, result.height) == (180, 320)
    assert result.frame_count == 60
    assert result.fps == result.frame_rate == 30
    assert result.duration == result.duration_seconds == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"width": 0},
        {"height": 321},
        {"fps": 0},
        {"duration": 0},
        {"frame_count": 61},
        {"frame_count": 1, "fps": 1, "duration": 1},
    ],
)
def test_render_result_rejects_inconsistent_details(
    tmp_path: Path,
    overrides: dict[str, int],
) -> None:
    arguments: dict[str, object] = {
        "output_path": tmp_path / "output.mp4",
        "width": 180,
        "height": 320,
        "frame_count": 60,
        "fps": 30,
        "duration": 2,
    }
    arguments.update(overrides)

    with pytest.raises(ValueError, match="render result"):
        RenderResult(**arguments)  # type: ignore[arg-type]


def test_output_publication_error_is_a_render_error() -> None:
    assert issubclass(OutputPublicationError, RenderError)
    assert issubclass(RenderRequestError, ValueError)


def test_frame_timeline_defaults_to_ten_seconds_at_thirty_fps() -> None:
    timeline = build_frame_timeline(valid_dataset())

    assert isinstance(timeline, FrameTimeline)
    assert len(timeline) == 300
    assert len(timeline) == DEFAULT_DURATION_SECONDS * DEFAULT_FPS
    assert timeline.timestamps[0] == pd.Timestamp("2024-01-01", tz="UTC")
    assert timeline.timestamps[-1] == pd.Timestamp("2024-01-02", tz="UTC")


@pytest.mark.parametrize(
    ("duration_seconds", "fps"),
    [
        (1, 2),
        (1, 60),
        (60, 1),
        (60, 60),
    ],
)
def test_frame_timeline_timing_bounds_are_inclusive(
    duration_seconds: int,
    fps: int,
) -> None:
    timeline = build_frame_timeline(
        valid_dataset(),
        duration_seconds=duration_seconds,
        fps=fps,
    )

    assert len(timeline) == duration_seconds * fps


def test_frame_timeline_frame_count_is_duration_times_fps() -> None:
    timeline = build_frame_timeline(
        valid_dataset(),
        duration_seconds=2,
        fps=7,
    )

    assert len(timeline) == 14


def test_frame_timeline_rejects_single_frame_timing() -> None:
    with pytest.raises(RenderRequestError, match="frame_count"):
        build_frame_timeline(
            valid_dataset(),
            duration_seconds=1,
            fps=1,
        )


def test_frame_timeline_endpoints_match_source_time_range() -> None:
    dataset = make_dataset(
        ("2024-03-01", "B", 30.0),
        ("2024-01-01", "A", 10.0),
        ("2024-02-01", "A", 20.0),
        ("2024-04-01", "B", 40.0),
    )

    timeline = build_frame_timeline(
        dataset,
        duration_seconds=2,
        fps=5,
    )

    assert timeline.timestamps[0] == dataset["timestamp"].min()
    assert timeline.timestamps[-1] == dataset["timestamp"].max()
    assert timeline.timestamps[0] == pd.Timestamp("2024-01-01", tz="UTC")
    assert timeline.timestamps[-1] == pd.Timestamp("2024-04-01", tz="UTC")


def test_frame_timeline_is_strictly_increasing() -> None:
    timeline = build_frame_timeline(
        valid_dataset(),
        duration_seconds=1,
        fps=60,
    )

    timestamps = timeline.timestamps
    assert len(timestamps) == 60
    assert all(
        timestamps[index - 1] < timestamps[index] for index in range(1, len(timestamps))
    )


def test_building_frame_timeline_does_not_modify_dataset() -> None:
    dataset = make_dataset(
        ("2024-01-03", "B", 30.0),
        ("2024-01-01", "A", 10.0),
        ("2024-01-02", "A", 20.0),
    )
    original = dataset.copy(deep=True)

    build_frame_timeline(dataset, duration_seconds=2, fps=5)

    pd.testing.assert_frame_equal(dataset, original)


def test_unrepresentable_frame_range_is_rejected() -> None:
    dataset = make_dataset(
        ("2024-01-01 00:00:00.000000000", "A", 1.0),
        ("2024-01-01 00:00:00.000000001", "A", 2.0),
    )

    with pytest.raises(FrameTimelineError, match="cannot represent"):
        build_frame_timeline(
            dataset,
            duration_seconds=1,
            fps=3,
        )


def test_two_frames_across_one_nanosecond_are_representable() -> None:
    dataset = make_dataset(
        ("2024-01-01 00:00:00.000000000", "A", 1.0),
        ("2024-01-01 00:00:00.000000001", "A", 2.0),
    )

    timeline = build_frame_timeline(
        dataset,
        duration_seconds=1,
        fps=2,
    )

    assert timeline.timestamps == (
        pd.Timestamp("2024-01-01 00:00:00.000000000", tz="UTC"),
        pd.Timestamp("2024-01-01 00:00:00.000000001", tz="UTC"),
    )


@pytest.mark.parametrize("duration_seconds", [0, -1, 61, 1.5, True, "10"])
def test_frame_timeline_builder_rejects_invalid_duration(
    duration_seconds: object,
) -> None:
    with pytest.raises(RenderRequestError, match="duration_seconds"):
        build_frame_timeline(
            valid_dataset(),
            duration_seconds=cast(int, duration_seconds),
        )


@pytest.mark.parametrize("fps", [0, -1, 61, 29.97, False, "30"])
def test_frame_timeline_builder_rejects_invalid_fps(fps: object) -> None:
    with pytest.raises(RenderRequestError, match="fps"):
        build_frame_timeline(
            valid_dataset(),
            fps=cast(int, fps),
        )


_FAKE_ENCODED_VIDEO = b"fake encoded video"


class FakeEncoder:
    """In-memory VideoEncoder that records its inputs and writes a sentinel."""

    def __init__(
        self,
        *,
        error: VideoEncoderError | None = None,
        on_encode: Callable[[Path], None] | None = None,
    ) -> None:
        self.frames: list[bytes] = []
        self.frame_count = 0
        self.fps = 0
        self.width = 0
        self.height = 0
        self.destination: Path | None = None
        self.encode_calls = 0
        self.close_calls = 0
        self._error = error
        self._on_encode = on_encode

    def encode(
        self,
        frames: Iterable[bytes],
        frame_count: int,
        fps: int,
        width: int,
        height: int,
        destination: str | PathLike[str],
    ) -> None:
        self.encode_calls += 1
        self.frame_count = frame_count
        self.fps = fps
        self.width = width
        self.height = height
        self.destination = Path(destination)
        self.frames = list(frames)
        self.destination.write_bytes(_FAKE_ENCODED_VIDEO)
        if self._on_encode is not None:
            self._on_encode(self.destination)
        if self._error is not None:
            raise self._error

    def close(self) -> None:
        self.close_calls += 1


class _RecordingRenderer(LineRaceRenderer):
    """LineRaceRenderer that exposes created instances and close calls."""

    instances: ClassVar[list[_RecordingRenderer]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.close_calls = 0
        _RecordingRenderer.instances.append(self)

    def close(self) -> None:
        self.close_calls += 1
        super().close()


@pytest.fixture
def renderer_instances(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[list[_RecordingRenderer]]:
    _RecordingRenderer.instances = []
    monkeypatch.setattr(render_module, "LineRaceRenderer", _RecordingRenderer)
    yield _RecordingRenderer.instances
    _RecordingRenderer.instances = []


def make_short_request(tmp_path: Path, **overrides: object) -> RenderRequest:
    arguments: dict[str, object] = {
        "theme": TEST_PRESET_NAME,
        "duration_seconds": 1,
        "fps": 2,
    }
    arguments.update(overrides)
    return make_request(tmp_path, **arguments)


def make_alias(target: Path, alias: Path, kind: str) -> Path:
    if kind == "same":
        return target
    if kind == "equivalent":
        nested = target.parent / "nested"
        nested.mkdir(exist_ok=True)
        return nested / ".." / target.name
    if kind == "symlink":
        alias.symlink_to(target.name)
        return alias
    if kind == "hardlink":
        alias.hardlink_to(target)
        return alias
    raise ValueError(f"unknown alias kind: {kind}")


def temporary_siblings(output_path: Path) -> list[Path]:
    return sorted(output_path.parent.glob(f".{output_path.name}.*.mp4"))


def test_render_video_builds_timeline_and_frame_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = make_short_request(tmp_path)
    captured: dict[str, object] = {}
    real_build_timeline = render_module.build_frame_timeline
    real_prepare_frame_data = prepare_frame_data

    def recording_build_timeline(
        dataset: CanonicalDataset,
        duration_seconds: int = DEFAULT_DURATION_SECONDS,
        fps: int = DEFAULT_FPS,
    ) -> FrameTimeline:
        captured["timeline_args"] = (dataset, duration_seconds, fps)
        return real_build_timeline(
            dataset,
            duration_seconds=duration_seconds,
            fps=fps,
        )

    def recording_prepare_frame_data(
        dataset: CanonicalDataset,
        timeline: FrameTimeline,
    ) -> FrameDataset:
        captured["timeline"] = timeline
        return real_prepare_frame_data(dataset, timeline)

    monkeypatch.setattr(
        render_module,
        "build_frame_timeline",
        recording_build_timeline,
    )
    monkeypatch.setattr(
        render_module,
        "prepare_frame_data",
        recording_prepare_frame_data,
    )
    fake = FakeEncoder()

    render_video(request, fake)

    timeline_args = cast(
        tuple[CanonicalDataset, int, int],
        captured["timeline_args"],
    )
    assert timeline_args[0] is request.dataset
    assert timeline_args[1:] == (1, 2)
    timeline = cast(FrameTimeline, captured["timeline"])
    assert len(timeline) == request.frame_count == 2
    assert timeline.timestamps[0] == pd.Timestamp("2024-01-01", tz="UTC")
    assert timeline.timestamps[-1] == pd.Timestamp("2024-01-02", tz="UTC")


def test_render_video_streams_frame_count_frames_and_publishes_result(
    tmp_path: Path,
) -> None:
    output = tmp_path / "output.mp4"
    fake = FakeEncoder()
    request = make_short_request(tmp_path, output_path=output)

    result = render_video(request, fake)

    assert isinstance(result, RenderResult)
    assert result.output_path == output
    assert (result.width, result.height) == (180, 320)
    assert result.frame_count == 2
    assert result.fps == result.frame_rate == 2
    assert result.duration == result.duration_seconds == 1
    assert fake.encode_calls == 1
    assert fake.frame_count == 2
    assert fake.fps == 2
    assert (fake.width, fake.height) == (180, 320)
    destination = fake.destination
    assert destination is not None
    assert destination != output
    assert destination.parent == output.parent
    assert destination.name.startswith(".output.mp4.")
    assert destination.suffix == ".mp4"
    assert len(fake.frames) == 2
    assert all(len(frame) == 180 * 320 * 3 for frame in fake.frames)
    assert fake.frames[0] != fake.frames[1]
    assert output.read_bytes() == _FAKE_ENCODED_VIDEO
    assert not destination.exists()
    assert temporary_siblings(output) == []


def test_render_video_closes_renderer_and_encoder_on_success(
    tmp_path: Path,
    renderer_instances: list[_RecordingRenderer],
) -> None:
    fake = FakeEncoder()

    render_video(make_short_request(tmp_path), fake)

    assert fake.close_calls == 1
    assert len(renderer_instances) == 1
    assert renderer_instances[0].close_calls == 1
    assert renderer_instances[0].is_closed


def test_render_video_cleans_up_when_encoder_fails(
    tmp_path: Path,
    renderer_instances: list[_RecordingRenderer],
) -> None:
    output = tmp_path / "output.mp4"
    fake = FakeEncoder(error=VideoEncodingError("encoder exploded"))

    with pytest.raises(VideoEncodingError, match="encoder exploded"):
        render_video(make_short_request(tmp_path, output_path=output), fake)

    assert fake.close_calls == 1
    assert len(renderer_instances) == 1
    assert renderer_instances[0].close_calls == 1
    destination = fake.destination
    assert destination is not None
    assert not destination.exists()
    assert not output.exists()
    assert temporary_siblings(output) == []


def test_render_video_cleans_up_when_renderer_fails(
    tmp_path: Path,
    renderer_instances: list[_RecordingRenderer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "output.mp4"
    fake = FakeEncoder()

    def failing_frames(self: _RecordingRenderer) -> Iterator[bytes]:
        yield b"\x00" * (180 * 320 * 3)
        raise RuntimeError("renderer exploded")

    monkeypatch.setattr(_RecordingRenderer, "frames", failing_frames)

    with pytest.raises(RenderError, match="could not render frame 1"):
        render_video(make_short_request(tmp_path, output_path=output), fake)

    assert fake.close_calls == 1
    assert len(renderer_instances) == 1
    assert renderer_instances[0].close_calls == 1
    assert not output.exists()
    assert temporary_siblings(output) == []


def test_missing_output_parent_is_rejected_before_encoder(
    tmp_path: Path,
) -> None:
    output = tmp_path / "missing" / "output.mp4"
    fake = FakeEncoder()
    request = make_short_request(tmp_path, output_path=output)

    with pytest.raises(OutputPublicationError, match="parent directory does not exist"):
        render_video(request, fake)

    assert fake.encode_calls == 0
    assert not output.exists()


def test_existing_output_without_overwrite_is_rejected_before_rendering(
    tmp_path: Path,
    renderer_instances: list[_RecordingRenderer],
) -> None:
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    fake = FakeEncoder()

    with pytest.raises(OutputPublicationError, match="already exists"):
        render_video(make_short_request(tmp_path, output_path=output), fake)

    assert fake.encode_calls == 0
    assert renderer_instances == []
    assert output.read_bytes() == b"previous video"
    assert temporary_siblings(output) == []


def test_overwrite_replaces_output_only_after_successful_encode(
    tmp_path: Path,
) -> None:
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    observed: list[tuple[bytes, Path]] = []

    def observe_destination(destination: Path) -> None:
        observed.append((output.read_bytes(), destination))

    fake = FakeEncoder(on_encode=observe_destination)
    request = make_short_request(
        tmp_path,
        output_path=output,
        overwrite=True,
    )

    result = render_video(request, fake)

    assert len(observed) == 1
    observed_output, observed_destination = observed[0]
    assert observed_output == b"previous video"
    assert observed_destination == fake.destination
    assert observed_destination != output
    assert result.output_path == output
    assert output.read_bytes() == _FAKE_ENCODED_VIDEO
    assert temporary_siblings(output) == []


def test_failed_overwrite_leaves_existing_output_and_removes_temp(
    tmp_path: Path,
) -> None:
    output = tmp_path / "output.mp4"
    output.write_bytes(b"previous video")
    fake = FakeEncoder(error=VideoEncodingError("encoder exploded"))
    request = make_short_request(
        tmp_path,
        output_path=output,
        overwrite=True,
    )

    with pytest.raises(VideoEncodingError, match="encoder exploded"):
        render_video(request, fake)

    assert output.read_bytes() == b"previous video"
    destination = fake.destination
    assert destination is not None
    assert not destination.exists()
    assert temporary_siblings(output) == []


@pytest.mark.parametrize("alias_kind", ["same", "equivalent", "symlink", "hardlink"])
def test_output_aliasing_source_is_rejected_before_rendering(
    tmp_path: Path,
    renderer_instances: list[_RecordingRenderer],
    alias_kind: str,
) -> None:
    source = tmp_path / "source.csv"
    source.write_text("timestamp,series,value\n", encoding="utf-8")
    output = make_alias(source, tmp_path / "output.mp4", alias_kind)
    fake = FakeEncoder()
    request = make_short_request(
        tmp_path,
        output_path=output,
        source_path=source,
    )

    with pytest.raises(RenderRequestError, match="source_path"):
        render_video(request, fake)

    assert fake.encode_calls == 0
    assert renderer_instances == []
    assert source.read_text(encoding="utf-8") == "timestamp,series,value\n"
    assert temporary_siblings(tmp_path / "output.mp4") == []


@pytest.mark.parametrize("alias_kind", ["same", "equivalent", "symlink", "hardlink"])
def test_output_aliasing_error_report_is_rejected_before_rendering(
    tmp_path: Path,
    renderer_instances: list[_RecordingRenderer],
    alias_kind: str,
) -> None:
    error_report = tmp_path / "errors.csv"
    error_report.write_text("error report", encoding="utf-8")
    output = make_alias(error_report, tmp_path / "output.mp4", alias_kind)
    fake = FakeEncoder()
    request = make_short_request(
        tmp_path,
        output_path=output,
        error_report_path=error_report,
    )

    with pytest.raises(RenderRequestError, match="error_report_path"):
        render_video(request, fake)

    assert fake.encode_calls == 0
    assert renderer_instances == []
    assert error_report.read_text(encoding="utf-8") == "error report"


def test_missing_output_destination_does_not_collide_with_existing_paths(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.csv"
    source.write_text("source", encoding="utf-8")
    output = tmp_path / "output.mp4"
    fake = FakeEncoder()
    request = make_short_request(
        tmp_path,
        output_path=output,
        source_path=source,
        error_report_path=tmp_path / "errors.csv",
    )

    result = render_video(request, fake)

    assert result.output_path == output
    assert fake.encode_calls == 1
    assert output.read_bytes() == _FAKE_ENCODED_VIDEO
    assert source.read_text(encoding="utf-8") == "source"


def test_destination_appearing_during_render_is_not_replaced(
    tmp_path: Path,
    renderer_instances: list[_RecordingRenderer],
) -> None:
    output = tmp_path / "output.mp4"
    appeared = b"appeared during render"

    def create_destination(destination: Path) -> None:
        del destination
        output.write_bytes(appeared)

    fake = FakeEncoder(on_encode=create_destination)

    with pytest.raises(OutputPublicationError, match="appeared during rendering"):
        render_video(make_short_request(tmp_path, output_path=output), fake)

    assert output.read_bytes() == appeared
    assert fake.close_calls == 1
    assert len(renderer_instances) == 1
    assert renderer_instances[0].close_calls == 1
    destination = fake.destination
    assert destination is not None
    assert not destination.exists()
    assert temporary_siblings(output) == []
