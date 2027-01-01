# Requirements Document

## Introduction

This specification defines the first end-to-end video-rendering milestone for DataReels. It covers a data-driven theme model, a default vertical theme and a small test theme, frame-timeline generation, a progressive line-race renderer, FFmpeg-backed MP4 encoding, the `datareels render` command, and FFmpeg support in the local and container runtime. The milestone turns a validated Canonical_Dataset into an MP4 without implementing the Lambda handler.

Bar-race and pie/donut renderers, theme archive loading, user-supplied theme files, custom font uploading, per-series colour overrides, audio, transitions, S3 output, and Lambda handlers are outside this specification's scope. The theme model must remain compatible with a future versioned theme-pack format without requiring archive concepts in this milestone.

## Glossary

- **Theme**: The data-driven visual configuration used by renderers, including dimensions, colours, font settings, safe areas, and optional watermark settings.
- **Theme_Preset**: A named, built-in Theme configuration.
- **Watermark**: An optional image composited into each rendered frame using Theme settings.
- **Render_Request**: The validated request containing the source dataset, output destination, Theme, title, duration, frame rate, and overwrite policy.
- **Frame_Timeline**: The ordered timestamps at which source data is sampled for video frames.
- **Frame_Count**: The exact number of video frames, equal to duration in seconds multiplied by frames per second.
- **Line_Race_Renderer**: The renderer that progressively reveals one or more time-series lines.
- **Frame**: One RGB image produced by the Line_Race_Renderer for the Video_Encoder.
- **Video_Encoder**: The component that streams Frames to FFmpeg and produces the Output_Video.
- **Output_Video**: The MP4 file produced by a successful render.
- **FFmpeg**: The external executable used to encode video.
- **Render_Command**: The `datareels render` command-line interface.
- **Safe_Area**: The region inside a frame inside which chart labels and primary content are kept.

## Requirements

### Requirement 1: Theme Configuration and Presets

**User Story:** As a developer, I want renderers to consume a data-driven theme, so that video dimensions and styling can vary without rewriting chart code.

#### Acceptance Criteria

1.1 THE Theme SHALL define frame width, frame height, background colour, series colour palette, font family, optional font file, Safe_Area margins, and optional Watermark settings.

1.2 THE Theme SHALL be constructible through the Python API with custom values.

1.3 THE Theme SHALL provide a default `vertical_1080x1920` Theme_Preset with a width of 1080 pixels and a height of 1920 pixels.

1.4 THE Theme SHALL provide a `test_180x320` Theme_Preset with a width of 180 pixels and a height of 320 pixels for fast rendering tests.

1.5 THE Theme SHALL be representable without reference to a ZIP archive, manifest file, or extraction directory.

1.6 THE Theme SHALL NOT require fonts installed on the host operating system.

1.7 THE default Theme_Preset SHALL use a font bundled with Matplotlib or the DataReels package.

1.8 WHEN a custom font file is supplied, THE Theme SHALL make that font available to the renderer without relying on a system font installation.

1.9 THE Theme SHALL assign series colours deterministically from the sorted series identifiers, independent of rank or frame order.

1.10 WHERE the palette contains fewer colours than series, THE Theme SHALL cycle through the palette deterministically.

1.11 WHERE Watermark settings are absent, THE Line_Race_Renderer SHALL render no Watermark.

### Requirement 2: Theme Validation and Assets

**User Story:** As a user, I want invalid themes to fail clearly before rendering, so that I do not receive a corrupt video or a late FFmpeg failure.

#### Acceptance Criteria

2.1 IF a Theme width or height is not a positive even integer, THEN THE Theme SHALL report a validation error identifying the invalid dimension.

2.2 IF Safe_Area margins are negative or leave no renderable region, THEN THE Theme SHALL report a validation error.

2.3 IF the series colour palette is empty or contains an invalid colour, THEN THE Theme SHALL report a validation error.

2.4 IF a supplied font file or Watermark image does not exist or cannot be read, THEN THE Theme SHALL report a validation error identifying the asset.

2.5 IF Watermark opacity is outside the range from zero through one inclusive, THEN THE Theme SHALL report a validation error.

2.6 IF a Theme is invalid, THEN THE Render_Command SHALL stop before creating an Output_Video.

### Requirement 3: Render Timing and Frame Timeline

**User Story:** As a user, I want predictable video timing, so that the output duration and animation speed are known before rendering starts.

#### Acceptance Criteria

3.1 THE Render_Request SHALL default to a duration of 10 seconds and 30 frames per second.

3.2 THE Render_Request SHALL accept an integer duration from 1 through 60 seconds inclusive.

3.3 THE Render_Request SHALL accept an integer frame rate from 1 through 60 frames per second inclusive.

3.4 IF the duration multiplied by the frame rate is fewer than two frames, THEN THE Render_Request SHALL reject the timing configuration.

3.5 THE Render_Request SHALL set Frame_Count exactly to duration multiplied by frame rate.

3.6 WHEN a valid Canonical_Dataset is supplied, THE Frame_Timeline SHALL contain Frame_Count timestamps distributed from the earliest through the latest source timestamp inclusive.

3.7 THE Frame_Timeline SHALL preserve the source time range without modifying the Canonical_Dataset.

### Requirement 4: Progressive Line-Race Rendering

**User Story:** As a viewer, I want each line to reveal progressively over time, so that the video shows how the series develops.

#### Acceptance Criteria

4.1 THE Line_Race_Renderer SHALL produce Frames with the width and height specified by the Theme.

4.2 WHEN a Frame is rendered, THE Line_Race_Renderer SHALL show only observations and interpolated values at or before that Frame's timestamp.

4.3 THE Line_Race_Renderer SHALL keep the horizontal axis range fixed to the complete source time range for every Frame.

4.4 THE Line_Race_Renderer SHALL derive a fixed vertical axis range from all available source values and apply it to every Frame.

4.5 WHERE all source values are equal, THE Line_Race_Renderer SHALL expand the vertical axis range deterministically.

4.6 THE Line_Race_Renderer SHALL use the Theme's deterministic series colour assignment in every Frame.

4.7 WHERE a series is available at a Frame timestamp, THE Line_Race_Renderer SHALL show a leading-point marker for that series.

4.8 WHERE a series is unavailable at a Frame timestamp, THE Line_Race_Renderer SHALL omit that series' line and marker for that Frame.

4.9 WHERE a title is supplied, THE Line_Race_Renderer SHALL render the title inside the Safe_Area.

4.10 WHERE a Watermark is configured, THE Line_Race_Renderer SHALL composite it into every Frame using the Theme settings.

4.11 THE Line_Race_Renderer SHALL consume Frame_Dataset values and availability without reading CSV files or invoking validation.

4.12 THE Line_Race_Renderer SHALL produce RGB Frames suitable for the Video_Encoder.

### Requirement 5: FFmpeg Video Encoding

**User Story:** As a user, I want a standard MP4 output, so that the video can be played and shared on common platforms.

#### Acceptance Criteria

5.1 THE Video_Encoder SHALL produce an MP4 containing H.264 video with yuv420p pixel format and no audio.

5.2 THE Video_Encoder SHALL stream Frames to FFmpeg without accumulating all Frames in memory.

5.3 THE Output_Video SHALL contain exactly Frame_Count frames at the configured frame rate and Theme dimensions.

5.4 THE Video_Encoder SHALL use the `ffmpeg` executable on `PATH` by default.

5.5 WHERE the `FFMPEG_BINARY` environment variable is set, THE Video_Encoder SHALL use that executable path instead of the default.

5.6 IF the FFmpeg executable cannot be found or started, THEN THE Video_Encoder SHALL report an error identifying the executable problem.

5.7 IF FFmpeg exits non-zero, THEN THE Video_Encoder SHALL report an encoding error containing FFmpeg's diagnostic output.

5.8 THE Video_Encoder SHALL write to a temporary output and clean it up after encoding success or failure.

### Requirement 6: Render Command

**User Story:** As a CLI user, I want to render a video from a canonical CSV, so that I can use DataReels without writing Python.

#### Acceptance Criteria

6.1 THE DataReels CLI SHALL provide a `render` subcommand accepting one Canonical_CSV path.

6.2 THE Render_Command SHALL accept `--output`, `--duration`, `--fps`, `--theme`, `--title`, `--error-report`, and `--overwrite` options.

6.3 THE Render_Command SHALL require an Output_Video destination.

6.4 THE Render_Command SHALL default to the `vertical_1080x1920` Theme_Preset, 10-second duration, and 30 frames per second.

6.5 WHERE `--theme` names a registered Theme_Preset, THE Render_Command SHALL use that Theme.

6.6 WHEN rendering succeeds, THE Render_Command SHALL write a summary containing the output path, dimensions, Frame_Count, frame rate, and duration to standard output and return exit status zero.

6.7 IF source validation, Theme validation, rendering, or encoding fails, THEN THE Render_Command SHALL write diagnostics to standard error and return a non-zero exit status.

6.8 THE existing `datareels validate` command SHALL retain its behaviour.

### Requirement 7: Output Safety and Failure Handling

**User Story:** As a user, I want failed renders to leave existing files untouched, so that an error does not destroy a previous video or my input data.

#### Acceptance Criteria

7.1 IF the Output_Video parent directory does not exist, THEN THE Render_Command SHALL report an error before rendering.

7.2 IF the Output_Video already exists and `--overwrite` was not supplied, THEN THE Render_Command SHALL report an error before rendering.

7.3 WHERE `--overwrite` is supplied, THE Video_Encoder SHALL replace the Output_Video only after encoding succeeds.

7.4 IF the Output_Video identifies the same file as the Canonical_CSV source or Error_Report destination, THEN THE Render_Command SHALL reject the request before rendering.

7.5 IF source validation fails, THEN THE Render_Command SHALL NOT create or modify an Output_Video.

7.6 IF rendering or encoding fails, THEN THE Render_Command SHALL remove temporary output and leave any existing Output_Video unchanged.

7.7 IF the Error_Report destination identifies the same file as the Output_Video, THEN THE Render_Command SHALL reject the request before rendering.

### Requirement 8: Runtime, Container, and Documentation

**User Story:** As a developer, I want the rendering milestone to work in the supported runtime and container, so that local and Lambda execution use the same encoder path.

#### Acceptance Criteria

8.1 THE Lambda container image SHALL contain an FFmpeg executable available on `PATH`.

8.2 THE Lambda container image SHALL support rendering a video with the `test_180x320` Theme_Preset.

8.3 THE CI test environment SHALL provide FFmpeg for encoder integration tests.

8.4 THE project documentation SHALL describe the local FFmpeg prerequisite and the `datareels render` command.

8.5 THE project documentation SHALL state that the Lambda handler and S3 output are not part of this milestone.
