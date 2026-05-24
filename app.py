from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mdmaker.config import AppPaths
from mdmaker.dry_test import run_synthetic_dry_test
from mdmaker.ingest import IngestService
from mdmaker.ui import run as run_ui


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MD Maker desktop converter")
    parser.add_argument("--headless", action="store_true", help="Run without the desktop UI.")
    parser.add_argument("--dry-run", action="store_true", help="Convert and evaluate without writing outputs.")
    parser.add_argument(
        "--formats",
        default="md,csv,pdf",
        help="Comma-separated output formats. Supported: md,csv,pdf",
    )
    parser.add_argument("--no-eval", action="store_true", help="Disable fidelity evaluation.")
    parser.add_argument("--dry-test", action="store_true", help="Run the synthetic dry test corpus.")
    return parser.parse_args()


def parse_formats(raw_formats: str) -> set[str]:
    valid = {"md", "csv", "pdf"}
    parsed = {item.strip().lower() for item in raw_formats.split(",") if item.strip()}
    selected = parsed & valid
    return selected or {"md"}


def main() -> int:
    args = parse_args()
    formats = parse_formats(args.formats)

    if args.dry_test:
        summary = run_synthetic_dry_test(formats=formats, threshold=0.97, log=print)
        return _summary_exit_code(summary)

    if args.headless:
        app_paths = AppPaths.from_root(ROOT)
        service = IngestService(app_paths)
        summary = service.run(
            print,
            formats=formats,
            dry_run=args.dry_run,
            evaluate=not args.no_eval or args.dry_run,
        )
        return _summary_exit_code(summary)

    run_ui(ROOT)
    return 0


def _summary_exit_code(summary: object) -> int:
    evaluations = getattr(summary, "evaluations", None) or []
    failed_outputs = sum(1 for item in evaluations for output in item.by_format if not output.passed)
    failed_files = getattr(summary, "failed", 0)
    return 1 if failed_files or failed_outputs else 0


if __name__ == "__main__":
    raise SystemExit(main())
