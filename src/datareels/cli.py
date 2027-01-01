"""Command-line validation and video rendering for DataReels."""

import argparse
import sys
from collections.abc import Sequence
from typing import NoReturn

from datareels.encoder import VideoEncoderError
from datareels.errors import (
    ValidationReport,
    format_console_issue,
    write_console_report,
    write_error_report,
)
from datareels.interpolate import FrameTimelineError
from datareels.preparation import (
    DataValidationError,
    read_csv_source,
    validate_source_result,
)
from datareels.render import (
    DEFAULT_DURATION_SECONDS,
    DEFAULT_FPS,
    RenderError,
    RenderRequest,
    RenderRequestError,
    render_video,
    validate_output_identity,
)
from datareels.theme import (
    DEFAULT_PRESET_NAME,
    ThemeNotFoundError,
    ThemeValidationError,
    get_theme_preset,
)


class _ParserExit(Exception):
    """Carry an argparse exit status back through the testable entrypoint."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _ArgumentParser(argparse.ArgumentParser):
    """Argument parser that returns statuses instead of raising SystemExit."""

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if message:
            self._print_message(message, sys.stderr)
        raise _ParserExit(status)

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="datareels",
        description="Validate and prepare canonical time-series data.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser(
        "validate",
        help="validate one canonical CSV source",
        description="Validate one canonical CSV source.",
    )
    validate_parser.add_argument(
        "csv",
        metavar="CSV",
        help="path to the canonical CSV source",
    )
    validate_parser.add_argument(
        "--error-report",
        metavar="PATH",
        help="write validation issues to this CSV destination on failure",
    )

    render_parser = subparsers.add_parser(
        "render",
        help="render one canonical CSV source to an MP4 video",
        description="Validate one canonical CSV source and render an MP4 video.",
    )
    render_parser.add_argument(
        "csv",
        metavar="CSV",
        help="path to the canonical CSV source",
    )
    render_parser.add_argument(
        "--output",
        metavar="PATH",
        required=True,
        help="destination for the rendered MP4 video",
    )
    render_parser.add_argument(
        "--duration",
        metavar="N",
        type=int,
        default=DEFAULT_DURATION_SECONDS,
        help=(
            "video duration in seconds from 1 through 60 "
            f"(default: {DEFAULT_DURATION_SECONDS})"
        ),
    )
    render_parser.add_argument(
        "--fps",
        metavar="N",
        type=int,
        default=DEFAULT_FPS,
        help=(f"frames per second from 1 through 60 (default: {DEFAULT_FPS})"),
    )
    render_parser.add_argument(
        "--theme",
        metavar="NAME",
        default=DEFAULT_PRESET_NAME,
        help=f"registered theme preset (default: {DEFAULT_PRESET_NAME})",
    )
    render_parser.add_argument(
        "--title",
        metavar="TEXT",
        help="optional title rendered inside the theme safe area",
    )
    render_parser.add_argument(
        "--error-report",
        metavar="PATH",
        help="write validation issues to this CSV destination on failure",
    )
    render_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace an existing output video after a successful render",
    )
    return parser


def _validate_source(csv_path: str, error_report_path: str | None) -> int:
    try:
        dataset = validate_source_result(read_csv_source(csv_path))
    except DataValidationError as exc:
        report = exc.report
        write_console_report(report)

        if error_report_path is not None:
            output_issue = write_error_report(
                report,
                error_report_path,
                source_path=csv_path,
            )
            if output_issue is not None:
                print(format_console_issue(output_issue), file=sys.stderr)
        return 1

    print(
        f"Validated {len(dataset)} observations, "
        f"{dataset['series'].nunique()} distinct series, "
        f"{dataset['timestamp'].nunique()} distinct timestamps."
    )
    return 0


def _write_render_error_report(
    report: ValidationReport,
    *,
    csv_path: str,
    error_report_path: str,
    output_path: str,
) -> None:
    """Write a source-failure report unless it would replace the output video."""

    try:
        validate_output_identity(
            output_path=output_path,
            error_report_path=error_report_path,
        )
    except RenderRequestError as exc:
        print(exc, file=sys.stderr)
        return

    output_issue = write_error_report(
        report,
        error_report_path,
        source_path=csv_path,
    )
    if output_issue is not None:
        print(format_console_issue(output_issue), file=sys.stderr)


def _render_source(
    csv_path: str,
    *,
    output_path: str,
    duration_seconds: int,
    fps: int,
    theme_name: str,
    title: str | None,
    error_report_path: str | None,
    overwrite: bool,
) -> int:
    try:
        dataset = validate_source_result(read_csv_source(csv_path))
    except DataValidationError as exc:
        report = exc.report
        write_console_report(report)

        if error_report_path is not None:
            _write_render_error_report(
                report,
                csv_path=csv_path,
                error_report_path=error_report_path,
                output_path=output_path,
            )
        return 1

    try:
        theme = get_theme_preset(theme_name)
        request = RenderRequest(
            dataset=dataset,
            output_path=output_path,
            source_path=csv_path,
            error_report_path=error_report_path,
            theme=theme,
            title=title,
            duration_seconds=duration_seconds,
            fps=fps,
            overwrite=overwrite,
        )
        result = render_video(request)
    except (
        ThemeNotFoundError,
        ThemeValidationError,
        RenderRequestError,
        FrameTimelineError,
        RenderError,
        VideoEncoderError,
        OSError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 1
    except ValueError as exc:
        # Encoder construction and other boundary adapters can surface invalid
        # user-supplied values before their dedicated error types are raised.
        print(exc, file=sys.stderr)
        return 1

    print(
        f"Rendered {result.output_path}: "
        f"{result.width}x{result.height}, "
        f"{result.frame_count} frames, "
        f"{result.fps} fps, "
        f"{result.duration} seconds."
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the DataReels command line and return a process exit status."""

    parser = _build_parser()
    try:
        arguments = parser.parse_args(argv)
    except _ParserExit as exit_status:
        return exit_status.status

    if arguments.command == "validate":
        return _validate_source(arguments.csv, arguments.error_report)
    if arguments.command == "render":
        return _render_source(
            arguments.csv,
            output_path=arguments.output,
            duration_seconds=arguments.duration,
            fps=arguments.fps,
            theme_name=arguments.theme,
            title=arguments.title,
            error_report_path=arguments.error_report,
            overwrite=arguments.overwrite,
        )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
