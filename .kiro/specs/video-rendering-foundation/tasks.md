# Implementation Plan

## Overview

Build the rendering foundation as a thin end-to-end slice: theme and frame timing, progressive line rendering, a replaceable video-encoder protocol with an FFmpeg adapter, render orchestration, the `datareels render` command, and container/CI support. FFmpeg-backed integration tests use the small test theme and short videos; unit and property tests remain independent of FFmpeg wherever possible.

## Tasks

- [x] 1. Shared foundations
  - [x] 1.1 Add NumPy as a direct runtime dependency for RGB frame conversion and update the locked dependencies. _Requirements: 4.12_
  - [x] 1.2 Extract shared resolved-path and file-identity handling into path_safety.py and update the error-report writer to use it without changing behaviour. _Requirements: 7.4, 7.7_
  - [x] 1.3 Add tests/test_path_safety.py for equivalent paths, symlinks, hard links, missing destinations, and resolution failures. _Requirements: 7.4, 7.7_

- [x] 2. Theme model and presets
  - [x] 2.1 Implement immutable Theme, SafeArea, and Watermark models with dimension, inset, palette, opacity, font, and asset validation plus theme-specific errors. _Requirements: 1.1, 1.2, 1.5, 1.6, 1.7, 1.8, 2.1, 2.2, 2.3, 2.4, 2.5_
  - [x] 2.2 Implement the vertical_1080x1920 and test_180x320 preset registry, deterministic sorted-series colour assignment, and palette cycling. _Requirements: 1.3, 1.4, 1.9, 1.10, 1.11_
  - [x] 2.3 Add tests/test_theme.py for presets, custom Python themes, validation, fonts, watermarks, serialization, and colour stability. _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 2.1, 2.2, 2.3, 2.4, 2.5_
  - [x] 2.4 Add tests/properties/test_theme_properties.py with Property 1 for theme validation and Property 2 for deterministic colour assignment and cycling, each with at least 100 examples. _Requirements: 1.2, 1.9, 1.10, 2.1, 2.2, 2.3, 2.5, 4.6_

- [x] 3. Frame timing and render request
  - [x] 3.1 Implement RenderRequest, RenderResult, and render error types with duration/frame-rate bounds and derived Frame_Count validation. _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5_
  - [x] 3.2 Implement the frame-timeline builder using inclusive pandas date ranges and existing FrameTimeline validation, preserving the source dataset. _Requirements: 3.6, 3.7_
  - [x] 3.3 Add frame-timing unit tests to tests/test_render.py for defaults, bounds, frame counts, exact endpoints, strict ordering, immutability, and unrepresentable ranges. _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7_
  - [x] 3.4 Add tests/properties/test_frame_timing_properties.py with Property 3 for frame count, endpoints, ordering, and dataset immutability, with at least 100 examples. _Requirements: 3.5, 3.6, 3.7_

- [x] 4. Progressive line renderer
  - [x] 4.1 Implement the frame-renderer protocol in charts/renderer.py and export the charts package. _Requirements: 4.11, 4.12_
  - [x] 4.2 Implement the Agg-backed line-race renderer with exact frame dimensions, progressive sample selection, fixed axes, stable colours, leading markers, title and watermark rendering, RGB conversion, and cleanup. _Requirements: 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10, 4.11, 4.12_
  - [x] 4.3 Add tests/test_line_race.py for dimensions, progressive reveal, fixed axes, equal-value ranges, unavailable series, markers, titles, watermarks, RGB layout, and cleanup. _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10, 4.11, 4.12_
  - [x] 4.4 Add tests/properties/test_line_race_properties.py with Property 4 for progressive sample selection and Property 5 for fixed axis ranges, each with at least 100 examples. _Requirements: 4.2, 4.3, 4.4, 4.5_

- [x] 5. Encoder abstraction and FFmpeg adapter
  - [x] 5.1 Implement the VideoEncoder protocol, generic encoder errors, and encoder_factory.py with default FFmpeg selection and FFMPEG_BINARY handling. _Requirements: 5.2, 5.4, 5.5, 5.6, 5.8_
  - [x] 5.2 Implement ffmpeg_encoder.py with H.264 encoder detection and fallback, raw-frame streaming, frame-size checks, stderr capture, process cleanup, and temporary-file handling. _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8_
  - [x] 5.3 Add tests/test_encoder.py for the protocol, fake-encoder injection, FFmpeg argument construction, encoder selection, and failure paths without requiring a real encode. _Requirements: 5.2, 5.4, 5.5, 5.6, 5.7, 5.8_
  - [x] 5.4 Add tests/integration/test_ffmpeg_encoder.py with real short encodes verifying H.264, yuv420p, no audio, exact frame count/rate/dimensions, stderr diagnostics, and temporary cleanup. _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8_

- [x] 6. Render orchestration and output publication
  - [x] 6.1 Implement render_video orchestration with injected or factory-created encoders, frame-timeline/frame-data construction, frame streaming, and renderer/encoder cleanup. _Requirements: 3.6, 3.7, 4.11, 4.12, 5.2, 5.8_
  - [x] 6.2 Implement output parent checks, source/error-report identity checks, temporary sibling files, no-replace publication, explicit overwrite, and failure cleanup. _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7_
  - [x] 6.3 Extend tests/test_render.py with fake-encoder orchestration tests, cleanup checks, and output-safety/publication tests. _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7_
  - [x] 6.4 Add tests/integration/test_render_pipeline.py for a short real render through validation, frame preparation, line rendering, encoding, and publication. _Requirements: 5.3, 7.6_

- [x] 7. Checkpoint rendering pipeline
  - [x] 7.1 Run the theme, timing, renderer, encoder, render, and integration tests with Ruff and mypy, and resolve failures before adding the CLI. _Requirements: 4.12, 5.3, 7.6, 7.7_

- [x] 8. CLI render command
  - [x] 8.1 Extend cli.py with the render subcommand, all documented options, theme/request validation, existing source-validation reporting, success summaries, and error handling while preserving validate. _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 7.4, 7.7_
  - [x] 8.2 Extend tests/test_cli.py with argument handling, success summaries, validation failures, theme/timing errors, error reports, output collisions, overwrite behaviour, and validate compatibility. _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7_
  - [x] 8.3 Run the CLI tests and resolve failures before container and documentation work. _Requirements: 6.6, 6.7, 6.8_

- [x] 9. Runtime, architecture, and documentation
  - [x] 9.1 Extend tests/test_architecture.py to enforce renderer/encoder protocol boundaries, path-safety dependencies, and the absence of FFmpeg imports from chart and protocol modules. _Requirements: 4.11_
  - [x] 9.2 Update the Dockerfile with the pinned, checksum-verified BtbN LGPL ARM64 FFmpeg archive and copy ffmpeg, ffprobe, and license files into the Lambda image. _Requirements: 8.1_
  - [x] 9.3 Add scripts/container_render_smoke.py and poe tasks for a container render/probe smoke test, including image loading and validate-task integration. _Requirements: 8.2_
  - [x] 9.4 Update the CI workflow to install FFmpeg for tests, load the built image, and run the container render smoke test. _Requirements: 8.1, 8.2, 8.3_
  - [x] 9.5 Update README documentation for FFmpeg prerequisites, render usage, theme presets and Python themes, and the deferred Lambda handler/S3 scope. _Requirements: 8.4, 8.5_
  - [x] 9.6 Run architecture tests, build the Lambda image, and run the container render smoke test; resolve failures before final validation. _Requirements: 8.1, 8.2, 8.3_

- [x] 10. Final checkpoint
  - [x] 10.1 Run the complete quality suite and Lambda image validation, including formatting, linting, strict typing, unit tests, property tests, architecture tests, FFmpeg integration tests, container smoke tests, and the coverage gate; confirm development-only tools remain outside the production dependency export. _Requirements: 4.12, 5.1, 5.3, 6.6, 7.6, 8.1, 8.2, 8.3_

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2"] },
    { "id": 1, "tasks": ["1.3", "2.1"] },
    { "id": 2, "tasks": ["2.2"] },
    { "id": 3, "tasks": ["2.3", "2.4", "3.1"] },
    { "id": 4, "tasks": ["3.2"] },
    { "id": 5, "tasks": ["3.3", "3.4", "4.1"] },
    { "id": 6, "tasks": ["4.2", "5.1"] },
    { "id": 7, "tasks": ["4.3", "4.4", "5.2"] },
    { "id": 8, "tasks": ["5.3", "5.4"] },
    { "id": 9, "tasks": ["6.1"] },
    { "id": 10, "tasks": ["6.2"] },
    { "id": 11, "tasks": ["6.3", "6.4"] },
    { "id": 12, "tasks": ["7.1"] },
    { "id": 13, "tasks": ["8.1"] },
    { "id": 14, "tasks": ["8.2"] },
    { "id": 15, "tasks": ["8.3"] },
    { "id": 16, "tasks": ["9.1", "9.2"] },
    { "id": 17, "tasks": ["9.3"] },
    { "id": 18, "tasks": ["9.4", "9.5"] },
    { "id": 19, "tasks": ["9.6"] },
    { "id": 20, "tasks": ["10.1"] }
  ]
}
```

## Notes

FFmpeg integration tests may skip with a clear reason when FFmpeg or a supported H.264 encoder is unavailable locally, but CI must run them. The Lambda smoke test must use the bundled libopenh264 path. Property tests are required regression coverage. Encoder substitution is a design requirement: orchestration tests must use an injected fake encoder, and no renderer or CLI code may depend on FFmpeg-specific types.
