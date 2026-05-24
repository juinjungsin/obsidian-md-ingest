from __future__ import annotations

import csv
import html
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .config import AppPaths, CSV_ENCODING, PDF_FONT_FAMILY, TEXT_ENCODING
from .utils import normalize_text, strip_markdown, yaml_escape


@dataclass
class TableData:
    name: str
    rows: list[list[str]]


@dataclass
class RenderedArtifact:
    output_format: str
    output_path: Path | None
    evaluation_text: str
    wrote_file: bool


class OutputRenderer:
    SUPPORTED_FORMATS = ("md", "csv", "pdf")

    def __init__(self, paths: AppPaths):
        self.paths = paths

    def render_all(
        self,
        source_path: Path,
        source_hash: str,
        result: "ConversionResult",
        output_stem: str,
        formats: set[str],
        dry_run: bool,
    ) -> dict[str, RenderedArtifact]:
        selected = formats or {"md"}
        artifacts: dict[str, RenderedArtifact] = {}

        for output_format in selected:
            if output_format == "md":
                artifacts[output_format] = self._render_markdown(
                    source_path, source_hash, result, output_stem, dry_run
                )
            elif output_format == "csv":
                artifacts[output_format] = self._render_csv(
                    result, output_stem, dry_run
                )
            elif output_format == "pdf":
                artifacts[output_format] = self._render_pdf(
                    source_path, result, output_stem, dry_run
                )

        return artifacts

    def output_path_for(self, output_format: str, output_stem: str) -> Path:
        if output_format == "md":
            return self.paths.output_dir / f"{output_stem}.md"
        if output_format == "csv":
            return self.paths.csv_dir / f"{output_stem}.csv"
        if output_format == "pdf":
            return self.paths.pdf_dir / f"{output_stem}.pdf"
        raise ValueError(f"Unknown output format: {output_format}")

    def _render_markdown(
        self,
        source_path: Path,
        source_hash: str,
        result: "ConversionResult",
        output_stem: str,
        dry_run: bool,
    ) -> RenderedArtifact:
        final_markdown = result.markdown

        if result.asset_dir and result.asset_dir.exists() and result.asset_reference_prefix:
            final_markdown = final_markdown.replace(
                f"({result.asset_reference_prefix}",
                f"(_assets/{output_stem}/",
            )

        frontmatter = "\n".join(
            [
                "---",
                f'source_name: {yaml_escape(source_path.name)}',
                f'source_path: {yaml_escape(str(source_path))}',
                f'source_ext: {yaml_escape(source_path.suffix.lower())}',
                f'source_hash: "{source_hash}"',
                f'converter: {yaml_escape(result.converter)}',
                "---",
                "",
            ]
        )
        content = frontmatter + final_markdown.strip() + "\n"
        output_path = None if dry_run else self.output_path_for("md", output_stem)
        if output_path is not None:
            output_path.write_text(content, encoding=TEXT_ENCODING)
        return RenderedArtifact(
            output_format="md",
            output_path=output_path,
            evaluation_text=strip_markdown(content),
            wrote_file=output_path is not None,
        )

    def _render_csv(
        self,
        result: "ConversionResult",
        output_stem: str,
        dry_run: bool,
    ) -> RenderedArtifact:
        output_path = None if dry_run else self.output_path_for("csv", output_stem)
        buffer_path = output_path
        temp_dir: Path | None = None

        if buffer_path is None:
            temp_dir = self._create_temp_dir("csv")
            buffer_path = temp_dir / f"{output_stem}.csv"

        with buffer_path.open("w", encoding=CSV_ENCODING, newline="") as handle:
            writer = csv.writer(handle)
            if result.tables:
                for index, table in enumerate(result.tables, start=1):
                    writer.writerow(["__table__", table.name or f"Table {index}"])
                    for row in table.rows:
                        writer.writerow(row)
                    writer.writerow([])
            else:
                writer.writerow(["content"])
                for line in _split_plain_text(result.plain_text):
                    writer.writerow([line])

        evaluation_text = _extract_text_from_csv(buffer_path)
        artifact = RenderedArtifact(
            output_format="csv",
            output_path=output_path,
            evaluation_text=evaluation_text,
            wrote_file=output_path is not None,
        )

        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
        return artifact

    def _render_pdf(
        self,
        source_path: Path,
        result: "ConversionResult",
        output_stem: str,
        dry_run: bool,
    ) -> RenderedArtifact:
        from .pdf_tools import extract_text_from_pdf

        output_path = None if dry_run else self.output_path_for("pdf", output_stem)
        pdf_path = output_path
        temp_dir: Path | None = None

        if pdf_path is None:
            temp_dir = self._create_temp_dir("pdf")
            pdf_path = temp_dir / f"{output_stem}.pdf"

        html_temp_dir = self._create_temp_dir("html")
        try:
            html_path = html_temp_dir / f"{output_stem}.html"
            html_path.write_text(self._build_pdf_html(source_path, result), encoding=TEXT_ENCODING)
            self._print_html_to_pdf(html_path, pdf_path)
        finally:
            shutil.rmtree(html_temp_dir, ignore_errors=True)

        extracted_text = normalize_text(extract_text_from_pdf(pdf_path))
        evaluation_text = normalize_text(result.plain_text or self._table_text(result.tables))
        if not extracted_text:
            raise RuntimeError("Generated PDF did not contain extractable text.")
        artifact = RenderedArtifact(
            output_format="pdf",
            output_path=output_path,
            evaluation_text=evaluation_text,
            wrote_file=output_path is not None,
        )
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
        return artifact

    def _build_pdf_html(self, source_path: Path, result: "ConversionResult") -> str:
        title = html.escape(result.title or source_path.stem)
        body_parts = [
            "<!doctype html>",
            "<html><head><meta charset='utf-8'>",
            "<style>",
            f"body{{font-family:'{PDF_FONT_FAMILY}','Segoe UI',sans-serif;margin:32px;color:#111;}}",
            "h1,h2{margin:0 0 12px 0;}",
            "p,li,pre{font-size:12px;line-height:1.55;}",
            "pre{white-space:pre-wrap;background:#fafafa;border:1px solid #ddd;padding:12px;}",
            "table{width:100%;border-collapse:collapse;margin:12px 0 18px 0;}",
            "th,td{border:1px solid #bbb;padding:6px 8px;font-size:11px;vertical-align:top;}",
            "th{background:#eee;}",
            "</style></head><body>",
            f"<h1>{title}</h1>",
            f"<p>Source: {html.escape(source_path.name)}</p>",
        ]

        if result.tables:
            for table in result.tables:
                body_parts.append(f"<h2>{html.escape(table.name or 'Table')}</h2>")
                body_parts.append("<table>")
                for row_index, row in enumerate(table.rows):
                    tag = "th" if row_index == 0 else "td"
                    body_parts.append("<tr>")
                    for cell in row:
                        body_parts.append(f"<{tag}>{html.escape(cell)}</{tag}>")
                    body_parts.append("</tr>")
                body_parts.append("</table>")
        else:
            plain_text = result.plain_text or strip_markdown(result.markdown)
            body_parts.append(f"<pre>{html.escape(plain_text)}</pre>")

        body_parts.append("</body></html>")
        return "".join(body_parts)

    def _print_html_to_pdf(self, html_path: Path, pdf_path: Path) -> None:
        edge = _find_edge()
        if edge is None:
            raise RuntimeError("PDF output requires Microsoft Edge to be installed.")

        user_data_dir = html_path.parent / "edge-profile"
        command = [
            str(edge),
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-crash-reporter",
            "--disable-features=Crashpad",
            "--no-pdf-header-footer",
            f"--user-data-dir={user_data_dir}",
            f"--print-to-pdf={pdf_path}",
            html_path.as_uri(),
        ]
        completed = subprocess.run(command, capture_output=True, check=False, timeout=90)
        if completed.returncode == 0:
            for _ in range(10):
                if pdf_path.exists():
                    break
                time.sleep(0.2)
        if completed.returncode != 0 or not pdf_path.exists():
            stderr = _decode_output(completed.stderr) or _decode_output(completed.stdout)
            raise RuntimeError(f"Edge PDF rendering failed: {stderr or 'unknown error'}")

    def _create_temp_dir(self, label: str) -> Path:
        temp_root = self.paths.eval_dir / "_tmp"
        temp_root.mkdir(parents=True, exist_ok=True)
        temp_dir = temp_root / f"{label}-{uuid4().hex}"
        temp_dir.mkdir(parents=True, exist_ok=True)
        return temp_dir

    def _table_text(self, tables: list[TableData]) -> str:
        chunks: list[str] = []
        for table in tables:
            chunks.append(table.name)
            for row in table.rows:
                chunks.append(" ".join(cell for cell in row if cell))
        return "\n".join(chunks)


def _split_plain_text(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _extract_text_from_csv(path: Path) -> str:
    parts: list[str] = []
    with path.open("r", encoding=CSV_ENCODING, newline="") as handle:
        reader = csv.reader(handle)
        for row in reader:
            for cell in row:
                if cell and cell != "__table__":
                    parts.append(cell)
    return normalize_text(" ".join(parts))


def _find_edge() -> Path | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    resolved = shutil.which("msedge")
    return Path(resolved) if resolved else None


def _decode_output(data: bytes | None) -> str:
    if not data:
        return ""
    return data.decode("utf-8", errors="ignore").strip() or data.decode("cp949", errors="ignore").strip()
