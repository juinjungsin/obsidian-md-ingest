from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MAX_INPUT_FILE_SIZE_MB = 50
MAX_INPUT_FILE_SIZE_BYTES = MAX_INPUT_FILE_SIZE_MB * 1024 * 1024
TEXT_ENCODING = "utf-8"
CSV_ENCODING = "utf-8-sig"
UI_FONT_FAMILY = "Malgun Gothic"
UI_MONO_FONT_FAMILY = "Malgun Gothic"
PDF_FONT_FAMILY = "Malgun Gothic"
OCR_LANGUAGES = ("kor", "kor+eng", "script/Hangul", "eng")


@dataclass(frozen=True)
class AppPaths:
    root: Path
    ingest_dir: Path
    output_dir: Path
    csv_dir: Path
    pdf_dir: Path
    log_dir: Path
    assets_dir: Path
    failed_dir: Path
    state_dir: Path
    eval_dir: Path
    tools_dir: Path
    manifest_path: Path

    @classmethod
    def from_root(cls, root: Path) -> "AppPaths":
        root = root.resolve()
        return cls(
            root=root,
            ingest_dir=root / "ingest",
            output_dir=root / "md",
            csv_dir=root / "csv",
            pdf_dir=root / "pdf",
            log_dir=root / "log",
            assets_dir=root / "md" / "_assets",
            failed_dir=root / "failed",
            state_dir=root / "state",
            eval_dir=root / "state" / "eval",
            tools_dir=root / "tools",
            manifest_path=root / "state" / "manifest.json",
        )

    def ensure(self) -> None:
        for directory in (
            self.ingest_dir,
            self.output_dir,
            self.csv_dir,
            self.pdf_dir,
            self.log_dir,
            self.assets_dir,
            self.failed_dir,
            self.state_dir,
            self.eval_dir,
            self.tools_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
