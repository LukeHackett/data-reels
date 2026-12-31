"""Command-line validation for canonical DataReels CSV sources."""

import argparse
import sys
from collections.abc import Sequence
from typing import NoReturn

from datareels.errors import (
    format_console_issue,
    write_console_report,
    write_error_report,
)
from datareels.preparation import (
    DataValidationError,
    read_csv_source,
    validate_source_result,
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


def main(argv: Sequence[str] | None = None) -> int:
    """Run the DataReels command line and return a process exit status."""

    parser = _build_parser()
    try:
        arguments = parser.parse_args(argv)
    except _ParserExit as exit_status:
        return exit_status.status

    if arguments.command == "validate":
        return _validate_source(arguments.csv, arguments.error_report)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
