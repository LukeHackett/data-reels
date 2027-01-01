# Design Document

## Overview

This design adds the first end-to-end rendering path to DataReels. A validated Canonical_Dataset is sampled on a Frame_Timeline, converted into a Frame_Dataset, rendered progressively by a line-race renderer, and streamed as raw RGB frames to FFmpeg. The encoder writes a temporary MP4 and publishes it only after successful encoding.

The milestone deliberately uses one chart type to prove the shared infrastructure. Themes are data-driven from the start, with a production vertical preset and a small test preset, while theme archives and user-supplied theme files remain future work.

## Key Decisions

| Concern | Decision | Rationale and alternatives |
| --- | --- | --- |
| Rendering backend | Matplotlib with the Agg canvas and no pyplot state | Produces deterministic off-screen RGB frames and works in the Lambda container. A FuncAnimation per chart would hide timing, cleanup, and encoder behaviour behind chart code. |
| Frame transport | Raw RGB bytes streamed to FFmpeg stdin | Avoids storing a video's worth of frames in memory or writing temporary image sequences. |
| Encoder | FFmpeg subprocess with argument arrays and no shell | Keeps untrusted paths and titles out of shell interpolation and makes failures observable. |
| Encoder abstraction | `VideoEncoder` protocol with an FFmpeg adapter | Rendering, orchestration, and output publication depend only on the protocol. A future PyAV or test encoder can replace FFmpeg without changing those layers. |
| Video codec | H.264 MP4 with yuv420p and no audio; prefer `libopenh264` and fall back to `libx264` when necessary | Produces broadly playable output. The Lambda image uses the LGPL/BSD OpenH264 path, while developer and CI FFmpeg builds can use their available H.264 encoder. See [FFmpeg legal considerations](https://ffmpeg.org/legal.html) and [OpenH264](https://github.com/cisco/openh264). |
| FFmpeg package | Pinned BtbN LGPL ARM64 static build, verified by SHA-256 | The build includes `libopenh264`, runs on the Amazon Linux 2023 Lambda base, and avoids runtime downloads. The selected asset is from [FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds) and is pinned rather than using a floating `latest` URL. |
| FFmpeg binaries | Copy `ffmpeg`, `ffprobe`, and the bundled license into the image | `ffmpeg` is required at runtime; `ffprobe` supports container smoke tests and diagnostics. The license file travels with the binaries. |
| Local and CI FFmpeg | Use the developer's `ffmpeg` on `PATH`; install FFmpeg in the CI test job | Local and CI commands match the runtime contract without requiring the Lambda image for every test. |
| Theme model | Frozen Pydantic models with a Python API and named presets | Gives validation, immutable renderer inputs, and JSON-compatible values for a future theme pack. No archive-specific fields are included. |
| Fonts | Bundled DejaVu Sans by default; explicit font-file registration when supplied | Avoids host-font differences between development and Lambda. Custom fonts are registered through Matplotlib rather than copied into system directories. |
| Safe areas | Fractional insets validated to leave a renderable region | Scales across dimensions and avoids fixed pixel margins. |
| Colour assignment | Sorted series identifiers mapped to palette indices | Keeps colours stable across frames and independent of rank. Palette cycling is deterministic. |
| Frame timing | `pandas.date_range` with `periods=Frame_Count` | Includes both data endpoints and spreads samples evenly across source time. A range too short for strictly increasing nanosecond frames is rejected. |
| Render orchestration | A `render.py` application service between CLI and renderer/encoder | Keeps CLI parsing, data validation, rendering, and process management separately testable. |
| Output publication | Temporary sibling file followed by atomic no-replace publication or `os.replace` for explicit overwrite | A failed render never leaves a partial MP4 or destroys an existing video. |
| Output identity | Shared path-identity helper used by error reports and video output | Reuses resolved-path and `samefile` checks for equivalent paths, symlinks, and hard links. |
| Runtime dependencies | Add NumPy as a direct dependency | The renderer uses NumPy to convert Agg's RGBA buffer to contiguous RGB bytes. Pandas already installs it, but direct use should be declared. |
| Future theme packs | Keep archive loading out of this milestone | A later loader can construct the same `Theme` model from a versioned manifest and extracted assets. |

## Architecture

```mermaid
flowchart LR
    CLI[datareels render] --> Validate[Existing source validation]
    Validate --> Canonical[Canonical dataset]
    Canonical --> Request[Render request]
    Theme[Theme preset or Python Theme] --> Request
    Request --> Timeline[Frame timeline builder]
    Timeline --> Prepare[Existing frame-data preparation]
    Canonical --> Prepare
    Prepare --> FrameData[Frame dataset]
    FrameData --> Renderer[Line-race renderer]
    Theme --> Renderer
    Renderer -->|RGB frame stream| Encoder[VideoEncoder protocol: FFmpeg adapter]
    Encoder --> Temp[Temporary MP4 sibling]
    Temp -->|Success only| Output[Output MP4]
```

### Module boundaries

```text
src/datareels/
├── preparation.py       # Existing CSV validation and canonical data
├── interpolate.py       # Existing frame timeline and frame dataset models
├── errors.py            # Existing validation reports and error output
├── path_safety.py       # Shared resolved-path and file-identity checks
├── theme.py             # Theme, safe area, watermark, and presets
├── render.py            # Render request, orchestration, and output publication
├── encoder.py           # VideoEncoder protocol and generic encoder errors
├── encoder_factory.py   # Default encoder selection
├── ffmpeg_encoder.py    # FFmpeg implementation of VideoEncoder
├── cli.py               # validate and render composition root
└── charts/
    ├── __init__.py
    ├── renderer.py      # Frame-renderer protocol
    └── line_race.py     # Progressive line renderer

tests/
├── test_path_safety.py
├── test_theme.py
├── test_render.py
├── test_line_race.py
├── test_encoder.py          # Encoder protocol and fake-adapter tests
├── test_cli.py              # Extended with render command tests
├── test_architecture.py     # Extended with rendering boundaries
├── integration/
│   ├── test_ffmpeg_encoder.py
│   └── test_render_pipeline.py
└── properties/
    ├── test_theme_properties.py
    ├── test_frame_timing_properties.py
    └── test_line_race_properties.py

scripts/
└── container_render_smoke.py
```

The dependency direction is `cli` → `render` → `charts.line_race` → `interpolate`/`theme`, with `render` also using `encoder`, `encoder_factory`, `preparation`, and `path_safety`. `encoder.py` defines the protocol and generic errors and depends only on the standard library. `ffmpeg_encoder.py` implements the protocol and is also standard-library only. `encoder_factory.py` selects the default implementation. `theme` does not import the renderer, encoder, CLI, or data-preparation modules. `preparation`, `interpolate`, and `errors` must not depend on rendering modules.

`path_safety.py` extracts the resolved-path and `samefile` logic already used by `write_error_report`. Both error reporting and video output use the same semantics.

## Components and Interfaces

### Theme

`Theme` is an immutable Pydantic model. Its fields are:

- `width` and `height`: positive even integers.
- `background`: a Matplotlib-compatible colour normalised to a stable representation.
- `palette`: a non-empty tuple of normalised colours.
- `font_family`: a non-empty family name, defaulting to `DejaVu Sans`.
- `font_path`: an optional readable font file.
- `font_scale`: an optional positive multiplier. When absent, the renderer derives scale from the smaller frame dimension relative to 1080 pixels.
- `safe_area`: a `SafeArea` value.
- `watermark`: an optional `Watermark` value.
- `text_colour` and `grid_colour`: optional explicit colours. When absent, the renderer derives readable values from the background.

`SafeArea` contains fractional `top`, `right`, `bottom`, and `left` insets. Each is in `[0, 1)`, and opposing insets must sum to less than one. `Watermark` contains an image path, opacity in `[0, 1]`, a corner position, and a width fraction in `(0, 1]`.

Pydantic validation errors are converted to concise theme diagnostics by the CLI. A supplied font or watermark path must exist and be readable; font parsing and image decoding failures remain render errors.

The preset registry contains `vertical_1080x1920` and `test_180x320`. `Theme.model_dump(mode="json")` provides a serialization path for a future theme-pack loader.

### Frame Timeline Builder

`build_frame_timeline(dataset, duration_seconds, fps)` computes `frame_count = duration_seconds * fps` and uses `pandas.date_range(start, end, periods=frame_count)`. The first and last timestamps are exactly the dataset's earliest and latest timestamps. The result is passed through the existing `FrameTimeline` validation, so any duplicate or non-increasing timestamp becomes a caller-facing timing error.

Timing validation rejects durations outside 1–60 seconds, frame rates outside 1–60 fps, and frame counts below two. The dataset is never mutated.

### Frame Renderer Protocol and Line Race

The renderer protocol exposes `frame_count`, `frame_size`, `render_frame(index)`, `frames()`, and `close()`. It yields RGB bytes and supports context-manager cleanup.

`LineRaceRenderer` owns one Agg figure and canvas. It creates the figure at exactly `theme.width × theme.height` pixels using a fixed DPI and never uses tight bounding-box output, which could change dimensions.

For each frame, the renderer:

- Uses only samples up to and including the current frame index.
- Omits a series entirely when its availability is false at the current frame.
- Updates line data and leading-point markers for available series.
- Keeps the x-axis fixed to the full source time range and the y-axis fixed to all available source values.
- Expands an all-equal y range deterministically.
- Uses the theme's stable series colour mapping and text/grid colours.
- Draws an optional title inside the Safe_Area and composites an optional Watermark.

A compact legend identifies multiple series. A single-series render does not need one.

The renderer returns contiguous `width × height × 3` RGB bytes. It does not read CSV files, invoke validation, or know about FFmpeg.

### Video Encoder Contract and FFmpeg Adapter

`VideoEncoder` is the only encoder interface used by `render.py`. It exposes `encode(frames, frame_count, fps, width, height, destination)` and `close()`, consumes frames incrementally, writes a video to the supplied destination, and raises `VideoEncoderError` subclasses. It has no FFmpeg-specific parameters, environment variables, or process concepts.

`render_video(request, encoder=None)` accepts an optional encoder for tests and alternative implementations. When it is omitted, the orchestrator obtains the default from `encoder_factory.create_video_encoder()`. A future PyAV adapter implements the same protocol and is selected through the factory or explicit injection. The renderer, CLI, and output-publication code remain unchanged.

`FFmpegVideoEncoder` implements the protocol. Its binary path, codec selection, bitrate, process management, and stderr handling are private adapter details.

Before rendering, `FFmpegVideoEncoder` queries `ffmpeg -encoders` once and selects `libopenh264` when available, otherwise `libx264`. If neither is available, it raises an encoder-unavailable error. The selection is cached per executable path for the process lifetime. Local and CI environments therefore work with common FFmpeg builds, while the Lambda image deterministically uses its bundled `libopenh264`.

`FFmpegVideoEncoder` starts FFmpeg with an argument list, `stdin=PIPE`, `stdout=DEVNULL`, and a temporary file for stderr. Using a file rather than an undrained pipe prevents stderr buffer deadlock. The encoder reads at most the tail of that file for diagnostics.

The FFmpeg command uses:

```text
ffmpeg -hide_banner -loglevel error -y
  -f rawvideo -pixel_format rgb24 -video_size WIDTHxHEIGHT -framerate FPS
  -i pipe:0
  -an -c:v SELECTED_H264_ENCODER -b:v BITRATE -pix_fmt yuv420p -fps_mode cfr
  -frames:v FRAME_COUNT -movflags +faststart -f mp4 TEMP_PATH
```

The bitrate is deterministic and dimension-aware, with a minimum for small test renders. `-frames:v` and constant frame-rate mode enforce the requested frame count. `-y` applies only to the private temporary path; it cannot overwrite the user's destination.

The encoder verifies each supplied frame is exactly `width × height × 3` bytes. If the frame iterator raises, stdin closes and the FFmpeg process is terminated and reaped. Non-zero exits raise an encoding error containing the stderr tail. Successful encoding leaves the completed MP4 at the supplied temporary path.

The encoder factory treats `FFMPEG_BINARY` as one executable path and does not split it into shell-like arguments. If it is unset, the FFmpeg adapter uses `ffmpeg` from `PATH`.

### Render Orchestration and Output Publication

`render_video(request)` performs these steps:

1. Validate output safety and the request's canonical dataset shape.
2. Build the Frame_Timeline and Frame_Dataset.
3. Construct the Line_Race_Renderer and obtain the injected VideoEncoder or the default from the encoder factory.
4. Create a unique temporary MP4 path in the output's parent directory.
5. Stream exactly Frame_Count frames through the VideoEncoder protocol.
6. Publish the completed temporary file and return a `RenderResult`.
7. Close the renderer and remove any temporary file on every failure path.

When overwrite is false, publication uses an atomic no-replace operation such as a same-filesystem hard link, then removes the temporary file. When overwrite is true, publication uses `os.replace`. If the destination appears during rendering and overwrite is false, publication fails rather than replacing it.

### CLI

The CLI adds `datareels render <csv> --output <path> [--duration N] [--fps N] [--theme NAME] [--title TEXT] [--error-report PATH] [--overwrite]`.

The command validates the source using the existing data-preparation path, creates a `Theme` from the selected preset, builds a `RenderRequest`, and calls `render_video`. It preserves the existing `validate` command's behaviour and stream handling.

Theme and request errors are formatted without tracebacks. Source validation failures use the existing console and optional CSV error reports. A successful render prints the output path, dimensions, frame count, frame rate, and duration to stdout.

### FFmpeg Packaging

The Dockerfile adds a pinned download stage using the BtbN LGPL ARM64 asset:

- Asset: `ffmpeg-n9.1-70-g8012bd6348-linuxarm64-lgpl-9.1.tar.xz`
- SHA-256: `24c9642b4c44511ea8ad638317e396bef1d4c6adcdea42484059e910de3051bc`
- Source: `https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-31-12-43/ffmpeg-n9.1-70-g8012bd6348-linuxarm64-lgpl-9.1.tar.xz`

The archive is downloaded only during the image build, verified with `sha256sum -c`, and extracted into a staging directory. The final image copies `bin/ffmpeg`, `bin/ffprobe`, and `LICENSE.txt` from that directory. No FFmpeg download occurs at Lambda runtime.

The CI test job installs FFmpeg with apt, exercising whichever supported H.264 encoder that build provides. The Docker build uses `load: true` so a subsequent step can run a container render smoke test against the bundled `libopenh264` path. The smoke test mounts a small script, validates an in-container CSV, renders with `test_180x320`, and probes the resulting MP4 with `ffprobe`.

## Data Models

### RenderRequest

A `RenderRequest` contains:

| Field | Meaning |
| --- | --- |
| `dataset` | A validated Canonical_Dataset |
| `source_path` | Optional source path used for output-identity checks |
| `output_path` | Requested MP4 destination |
| `error_report_path` | Optional error-report destination used for output-identity checks |
| `theme` | A Theme or resolved Theme_Preset |
| `title` | Optional chart title |
| `duration_seconds` | Integer from 1 through 60, default 10 |
| `fps` | Integer from 1 through 60, default 30 |
| `overwrite` | Whether an existing output may be replaced after success |
| `frame_count` | Derived `duration_seconds × fps`, at least two |

A `RenderResult` contains the output path, width, height, frame count, fps, and duration.

### Video Encoder Protocol

Video encoders expose:

| Operation | Contract |
| --- | --- |
| `encode(frames, frame_count, fps, width, height, destination)` | Consume RGB frames incrementally and write one video to the supplied temporary destination. Raise `VideoEncoderError` on failure. |
| `close()` | Release encoder resources; safe to call more than once |

The protocol has no FFmpeg-specific fields. `encoder_factory.create_video_encoder()` returns the default adapter, and `render_video` accepts an explicit encoder for tests or alternative implementations. A PyAV adapter can therefore replace the FFmpeg adapter without changing the renderer, CLI, request/result models, or output publication.

### Frame Renderer Protocol

Frame renderers expose:

| Operation | Contract |
| --- | --- |
| `frame_count` | Number of frames the renderer will yield |
| `frame_size` | `(width, height)` in pixels |
| `render_frame(index)` | One RGB byte string for a zero-based frame index |
| `frames()` | Iterator over exactly `frame_count` frames in order |
| `close()` | Release figure resources; safe to call more than once |

### Error Types

- `ThemeValidationError`: invalid theme values or assets.
- `ThemeNotFoundError`: unknown preset name.
- `RenderRequestError`: invalid dataset, timing, or output safety.
- `FrameTimelineError`: existing caller-facing timing error from `interpolate.py`.
- `RenderError`: renderer failure.
- `VideoEncoderError`: base error raised by any encoder adapter.
- `FFmpegNotFoundError`: missing or unstartable FFmpeg executable.
- `H264EncoderUnavailableError`: no supported H.264 encoder in the selected FFmpeg build.
- `VideoEncodingError`: non-zero FFmpeg exit, frame-size mismatch, or premature frame stream failure. The FFmpeg-specific errors above subclass `VideoEncoderError`.
- `OutputPublicationError`: destination collision or filesystem publication failure.

All user-facing errors carry concise messages and are caught by the CLI. Internal exceptions retain their cause for diagnostics.

## Error Handling

- Theme validation occurs before source rendering and rejects odd dimensions, empty palettes, invalid colours, unsafe insets, invalid opacity, and unreadable assets.
- Output parent existence and destination identity are checked before frame generation.
- Source validation failures reuse the existing console and optional CSV error reports and never create a temporary video.
- Frame timeline failures identify the timing configuration and do not invoke the encoder.
- Renderer failures close the figure and remove temporary output.
- FFmpeg startup failures identify the selected executable and do not leave output files.
- Missing `libopenh264` and `libx264` support produces an encoder-unavailable error before frame generation.
- FFmpeg non-zero exits include the captured stderr tail and remove temporary output.
- Existing output remains untouched unless `--overwrite` was supplied and encoding completed successfully.
- A destination that appears during rendering is not overwritten when overwrite is false.
- Output and error-report paths that identify the source or each other are rejected using the shared path-identity helper.

## Testing Strategy

### Architecture tests

Architecture rules enforce the encoder boundary: `encoder.py` and the renderer protocol contain no FFmpeg imports, chart modules do not import an encoder adapter, and `ffmpeg_encoder.py` does not import the renderer, CLI, or data-preparation modules. A fake encoder in the test suite demonstrates that orchestration does not require FFmpeg.

### Unit tests

Theme tests cover preset dimensions, custom Python themes, even dimensions, safe-area bounds, palette validation and cycling, deterministic series colours, font paths, watermark settings, and future-pack-compatible serialization.

Frame-timing tests cover default and custom durations, frame counts, exact endpoints, strict ordering, dataset immutability, and ranges too short for distinct frame timestamps.

Line-renderer tests use `test_180x320` and verify exact RGB frame size, progressive data selection, stable axis ranges, equal-value ranges, unavailable series, leading markers, titles, watermarks, and resource cleanup. Pixel-level assertions are limited to structural properties such as dimensions, non-empty output, and expected colour presence.

Render-orchestration tests inject a fake `VideoEncoder` so timeline construction, frame streaming, cleanup, and output publication are tested without FFmpeg. A shared encoder contract suite runs against the fake and FFmpeg adapters to verify identical frame-count, destination, and error semantics.

Path-safety tests cover equivalent paths, symlinks, hard links, missing destinations, and resolution failures.

### Integration tests

`tests/integration/test_ffmpeg_encoder.py` uses a real FFmpeg executable with short, low-resolution renders. They verify H.264 codec, yuv420p pixel format, dimensions, frame rate, exact frame count, no audio stream, stderr diagnostics, missing-binary behaviour, frame-size mismatches, and temporary-file cleanup. Tests skip with a clear reason when FFmpeg is unavailable locally or has no supported H.264 encoder; CI installs a compatible build.

CLI tests cover `validate` compatibility, successful render summaries, source validation failures, invalid themes and timing, output collisions, overwrite behaviour, error reports, and no partial output. The `FFMPEG_BINARY` override is tested with an invalid path.

### Container smoke test

A script mounted into the built Lambda image validates a small CSV, renders a short video with `test_180x320`, probes it with `ffprobe`, and checks codec, pixel format, dimensions, and frame count. This verifies the packaged FFmpeg binary and runtime path, not just the host installation.

### Property-based tests

Hypothesis tests live under `tests/properties/`: `test_theme_properties.py`, `test_frame_timing_properties.py`, and `test_line_race_properties.py`. They focus on pure, high-value invariants: theme validation and colour assignment, frame-timeline length and endpoints, progressive frame-data selection, and fixed axis-range calculation. Rendering pixel checks and FFmpeg process tests remain example/integration tests to keep the suite fast. Each property runs at least 100 generated examples.

## Correctness Properties

Each property below is universally quantified and has one corresponding Hypothesis test. Example and integration tests cover rendering, FFmpeg, filesystem, and container behaviour.

### Property 1: Theme validation accepts exactly valid configurations

For every Theme candidate with absent or readable assets, the Theme SHALL be constructible through the Python API exactly when its dimensions are positive even integers, its Safe_Area leaves a renderable region, its palette is non-empty and contains valid colours, and its Watermark opacity is in `[0, 1]`. Every accepted candidate SHALL expose the supplied custom values.

**Validates: Requirements 1.2, 2.1, 2.2, 2.3, 2.5**

### Property 2: Series colour assignment is order-independent and stable

For every set of series identifiers and every non-empty valid palette, the Theme SHALL assign the same colour to a series regardless of input order, frame index, or rank. The assignment SHALL follow sorted series identifiers and SHALL cycle through the palette deterministically when there are more series than colours.

**Validates: Requirements 1.9, 1.10, 4.6**

### Property 3: Frame timing preserves count, endpoints, order, and input

For every valid Canonical_Dataset, valid duration and frame rate with Frame_Count of at least two, and source range wide enough for distinct nanosecond timestamps, the Frame_Timeline SHALL contain exactly `duration_seconds × fps` timestamps, start exactly at the earliest source timestamp, end exactly at the latest source timestamp, and be strictly increasing. Building the timeline SHALL leave the Canonical_Dataset unchanged.

**Validates: Requirements 3.5, 3.6, 3.7**

### Property 4: Progressive frame selection never exposes future or unavailable samples

For every Frame_Dataset and zero-based frame index, the frame-selection helper SHALL return only samples at or before that index. If a series is unavailable at the current frame, its selection SHALL be empty; otherwise its selection SHALL contain only available samples from the current and earlier frames.

**Validates: Requirements 4.2**

### Property 5: Axis ranges are fixed and cover available data

For every Frame_Dataset, the computed horizontal limits SHALL be identical for every frame and cover the complete source time range. The computed vertical limits SHALL be identical for every frame and contain every available source value. For a constant finite value, the expanded vertical limits SHALL be deterministic, finite, and strictly contain that value.

**Validates: Requirements 4.3, 4.4, 4.5**
