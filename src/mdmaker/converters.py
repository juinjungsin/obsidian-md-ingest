from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from uuid import uuid4

from .config import AppPaths, OCR_LANGUAGES, TEXT_ENCODING
from .renderers import TableData
from .utils import normalize_text, strip_markdown


class ConversionError(RuntimeError):
    """Raised when a file cannot be converted."""


@dataclass
class ConversionResult:
    markdown: str
    converter: str
    plain_text: str
    title: str | None = None
    tables: list[TableData] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    asset_dir: Path | None = None
    asset_reference_prefix: str | None = None


class ConverterRouter:
    SUPPORTED_SUFFIXES = {
        ".html",
        ".htm",
        ".txt",
        ".pdf",
        ".docx",
        ".pptx",
        ".xlsx",
        ".xls",
        ".doc",
        ".ppt",
        ".hwp",
        ".hwpx",
    }

    def __init__(self, paths: AppPaths):
        self.paths = paths

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in self.SUPPORTED_SUFFIXES

    def convert(self, source_path: Path) -> ConversionResult:
        suffix = source_path.suffix.lower()
        handlers: dict[str, Callable[[Path], ConversionResult]] = {
            ".html": self._convert_html,
            ".htm": self._convert_html,
            ".txt": self._convert_text,
            ".pdf": self._convert_pdf,
            ".docx": self._convert_docx,
            ".pptx": self._convert_pptx,
            ".xlsx": self._convert_xlsx,
            ".xls": self._convert_legacy_office,
            ".doc": self._convert_legacy_office,
            ".ppt": self._convert_legacy_office,
            ".hwp": self._convert_hanword,
            ".hwpx": self._convert_hanword,
        }
        handler = handlers.get(suffix)
        if handler is None:
            raise ConversionError(f"Unsupported file type: {suffix}")
        return handler(source_path)

    def _convert_html(self, source_path: Path) -> ConversionResult:
        try:
            from markdownify import markdownify as to_markdown
        except ImportError as exc:
            raise ConversionError("HTML conversion requires the 'markdownify' package.") from exc

        html = source_path.read_text(encoding=TEXT_ENCODING, errors="ignore")
        markdown = to_markdown(html, heading_style="ATX")
        return ConversionResult(
            markdown=markdown.strip(),
            converter="markdownify",
            plain_text=strip_markdown(markdown),
            title=source_path.stem,
        )

    def _convert_text(self, source_path: Path) -> ConversionResult:
        text = source_path.read_text(encoding=TEXT_ENCODING, errors="ignore").strip()
        markdown = f"# {source_path.stem}\n\n{text}" if text else f"# {source_path.stem}"
        return ConversionResult(
            markdown=markdown,
            converter="plain-text",
            plain_text=normalize_text(text),
            title=source_path.stem,
        )

    def _convert_pdf(self, source_path: Path) -> ConversionResult:
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ConversionError("PDF conversion requires the 'pypdf' package.") from exc

        reader = PdfReader(str(source_path))
        sections: list[str] = [f"# {source_path.stem}"]
        plain_parts: list[str] = []
        warnings: list[str] = []
        missing_pages: list[int] = []

        for page_index, page in enumerate(reader.pages, start=1):
            page_text = page.extract_text(extraction_mode="layout") or ""
            cleaned = page_text.strip()
            sections.append(f"\n## Page {page_index}\n")
            if cleaned:
                sections.append(cleaned)
                plain_parts.append(cleaned)
            else:
                missing_pages.append(page_index)

        used_ocr = False
        if missing_pages:
            ocr_pages, ocr_warnings = self._extract_pdf_ocr(source_path, missing_pages)
            warnings.extend(ocr_warnings)
            for page_index in missing_pages:
                ocr_text = ocr_pages.get(page_index, "").strip()
                if not ocr_text:
                    continue
                used_ocr = True
                page_heading = f"\n## Page {page_index}\n"
                page_position = sections.index(page_heading)
                sections.insert(page_position + 1, ocr_text)
                plain_parts.append(ocr_text)

        if not plain_parts:
            warnings.append("PDF text extraction returned empty content, and OCR did not recover usable text.")

        markdown = "\n".join(sections).strip()
        return ConversionResult(
            markdown=markdown,
            converter="pypdf+tesseract" if used_ocr else "pypdf",
            plain_text=normalize_text("\n".join(plain_parts)),
            title=source_path.stem,
            warnings=warnings,
        )

    def _convert_docx(self, source_path: Path) -> ConversionResult:
        warnings: list[str] = []

        try:
            import mammoth
            from markdownify import markdownify as to_markdown
        except ImportError:
            return self._convert_with_markitdown(source_path)

        with source_path.open("rb") as handle:
            result = mammoth.convert_to_html(handle)

        if result.messages:
            warnings.extend(str(message) for message in result.messages)

        markdown = to_markdown(result.value, heading_style="ATX").strip()
        if markdown:
            return ConversionResult(
                markdown=markdown,
                converter="mammoth",
                plain_text=strip_markdown(markdown),
                title=source_path.stem,
                warnings=warnings,
            )

        fallback = self._convert_with_markitdown(source_path)
        fallback.warnings = [*warnings, *fallback.warnings]
        return fallback

    def _convert_pptx(self, source_path: Path) -> ConversionResult:
        try:
            from pptx import Presentation
        except ImportError:
            return self._convert_with_markitdown(source_path)

        presentation = Presentation(str(source_path))
        sections: list[str] = [f"# {source_path.stem}"]
        plain_parts: list[str] = []
        tables: list[TableData] = []
        warnings: list[str] = []

        for slide_index, slide in enumerate(presentation.slides, start=1):
            slide_heading = f"## Slide {slide_index}"
            slide_sections: list[str] = [slide_heading]
            slide_plain_parts: list[str] = [f"Slide {slide_index}"]
            slide_tables: list[TableData] = []

            title_shape = getattr(slide.shapes, "title", None)
            title_text = self._extract_shape_text(title_shape) if title_shape is not None else ""
            if title_text:
                slide_sections.append(f"\n### {title_text}\n")
                slide_plain_parts.append(title_text)

            body_blocks = self._extract_slide_body_blocks(
                slide=slide,
                slide_index=slide_index,
                title_shape_id=getattr(title_shape, "shape_id", None),
                tables=slide_tables,
            )
            if body_blocks:
                slide_sections.extend(body_blocks)
                slide_plain_parts.extend(block for block in body_blocks if normalize_text(block))

            notes_text = self._extract_slide_notes(slide)
            if notes_text:
                slide_sections.append("\n### Notes\n")
                slide_sections.append(notes_text)
                slide_plain_parts.append(notes_text)

            if not any(normalize_text(part) for part in slide_plain_parts[1:]):
                ocr_markdown, ocr_plain_text, ocr_warnings = self._extract_slide_ocr(slide, slide_index)
                warnings.extend(ocr_warnings)
                if ocr_plain_text:
                    slide_sections.append("\n### OCR\n")
                    slide_sections.append(ocr_markdown)
                    slide_plain_parts.append(ocr_plain_text)

            sections.append("\n".join(part for part in slide_sections if part).strip())
            plain_parts.extend(part for part in slide_plain_parts if normalize_text(part))
            tables.extend(slide_tables)

        markdown = "\n\n".join(part for part in sections if part).strip()
        plain_text = normalize_text("\n".join(plain_parts))
        if not plain_text:
            fallback = self._convert_with_markitdown(source_path)
            fallback.warnings = [*warnings, *fallback.warnings]
            return fallback

        return ConversionResult(
            markdown=markdown,
            converter="python-pptx",
            plain_text=plain_text,
            title=source_path.stem,
            tables=tables,
            warnings=warnings,
        )

    def _convert_xlsx(self, source_path: Path) -> ConversionResult:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ConversionError("XLSX conversion requires the 'openpyxl' package.") from exc

        workbook = load_workbook(filename=source_path, data_only=True, read_only=True)
        sections: list[str] = [f"# {source_path.stem}"]
        tables: list[TableData] = []

        for sheet in workbook.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            normalized = [list(row) for row in rows if any(cell not in (None, "") for cell in row)]
            sections.append(f"\n## Sheet: {sheet.title}\n")

            if not normalized:
                sections.append("_Empty sheet_\n")
                continue

            width = max(len(row) for row in normalized)
            table = [self._normalize_row(row, width) for row in normalized]
            header = table[0]
            if all(cell == "" for cell in header):
                header = [f"Column {index}" for index in range(1, width + 1)]
                table.insert(0, header)

            sections.append(self._markdown_table(table))
            tables.append(TableData(name=sheet.title, rows=table))

        markdown = "\n".join(sections).strip()
        return ConversionResult(
            markdown=markdown,
            converter="openpyxl",
            plain_text=self._tables_to_plain_text(tables) or strip_markdown(markdown),
            title=source_path.stem,
            tables=tables,
        )

    def _convert_legacy_office(self, source_path: Path) -> ConversionResult:
        soffice = self._find_soffice()
        if soffice is None:
            raise ConversionError(
                "Legacy Office conversion requires LibreOffice. Install it or place soffice.exe in PATH."
            )

        target_ext = {
            ".doc": "docx",
            ".ppt": "pptx",
            ".xls": "xlsx",
        }[source_path.suffix.lower()]

        temp_path = self._create_temp_dir("legacy-office")
        try:
            command = [
                str(soffice),
                "--headless",
                "--convert-to",
                target_ext,
                "--outdir",
                str(temp_path),
                str(source_path),
            ]
            completed = subprocess.run(command, capture_output=True, check=False)
            if completed.returncode != 0:
                stderr = self._decode_output(completed.stderr) or self._decode_output(completed.stdout)
                raise ConversionError(f"LibreOffice conversion failed: {stderr or 'unknown error'}")

            converted = temp_path / f"{source_path.stem}.{target_ext}"
            if not converted.exists():
                raise ConversionError("LibreOffice did not produce the expected converted file.")

            return self.convert(converted)
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def _convert_hanword(self, source_path: Path) -> ConversionResult:
        unhwp = self._find_unhwp()
        if unhwp is None:
            raise ConversionError(
                "HWP/HWPX conversion requires unhwp. Put unhwp.exe in PATH or in the local tools folder."
            )

        temp_path = self._create_temp_dir("unhwp")
        try:
            command = [
                str(unhwp),
                "convert",
                str(source_path),
                "-o",
                str(temp_path),
                "--formats",
                "md",
            ]
            completed = subprocess.run(command, capture_output=True, check=False)
            if completed.returncode != 0:
                stderr = self._decode_output(completed.stderr) or self._decode_output(completed.stdout)
                raise ConversionError(f"unhwp conversion failed: {stderr or 'unknown error'}")

            markdown_path = temp_path / "extract.md"
            if not markdown_path.exists():
                raise ConversionError("unhwp did not produce extract.md.")

            asset_dir = temp_path / "images"
            markdown_text = markdown_path.read_text(encoding=TEXT_ENCODING, errors="ignore")
            return ConversionResult(
                markdown=markdown_text.strip(),
                converter="unhwp",
                plain_text=strip_markdown(markdown_text),
                title=source_path.stem,
                asset_dir=asset_dir if asset_dir.exists() else None,
                asset_reference_prefix="images/",
            )
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def _convert_with_markitdown(self, source_path: Path) -> ConversionResult:
        try:
            from markitdown import MarkItDown
        except ImportError as exc:
            raise ConversionError(
                "This conversion path requires the 'markitdown' package. Install project requirements first."
            ) from exc

        converter = MarkItDown()
        result = converter.convert(str(source_path))
        markdown = getattr(result, "markdown", None) or getattr(result, "text_content", "")
        if not markdown or not markdown.strip():
            raise ConversionError("MarkItDown returned empty output.")
        title = getattr(result, "title", None) or source_path.stem
        plain_text = strip_markdown(markdown)
        warnings: list[str] = []
        if source_path.suffix.lower() == ".pptx" and not plain_text:
            ocr_markdown, ocr_plain_text, ocr_warnings = self._extract_pptx_ocr(source_path)
            warnings.extend(ocr_warnings)
            if ocr_plain_text:
                markdown = markdown.strip() + "\n\n## OCR Extracted Text\n\n" + ocr_markdown.strip()
                plain_text = ocr_plain_text
        if not plain_text and "![](" in markdown:
            warnings.append(
                "Image-only content detected. No local OCR pipeline is installed, so extracted text may be empty."
            )
        return ConversionResult(
            markdown=markdown.strip(),
            converter="markitdown",
            plain_text=plain_text,
            title=title,
            warnings=warnings,
        )

    def _normalize_row(self, row: list[object], width: int) -> list[str]:
        normalized = [self._stringify_cell(cell) for cell in row]
        normalized.extend([""] * (width - len(normalized)))
        return normalized

    def _markdown_table(self, rows: list[list[str]]) -> str:
        header = rows[0]
        lines = [
            "| " + " | ".join(header) + " |",
            "| " + " | ".join("---" for _ in header) + " |",
        ]
        for row in rows[1:]:
            lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines) + "\n"

    def _stringify_cell(self, value: object) -> str:
        if value is None:
            return ""
        text = str(value).replace("\n", " ").strip()
        return text.replace("|", "\\|")

    def _tables_to_plain_text(self, tables: list[TableData]) -> str:
        sections: list[str] = []
        for table in tables:
            sections.append(table.name)
            for row in table.rows:
                sections.append(" ".join(cell for cell in row if cell))
        return "\n".join(section for section in sections if section).strip()

    def _find_soffice(self) -> Path | None:
        candidates = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "LibreOffice" / "program" / "soffice.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "LibreOffice" / "program" / "soffice.exe",
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate

        resolved = shutil.which("soffice")
        return Path(resolved) if resolved else None

    def _find_unhwp(self) -> Path | None:
        local_tool = self.paths.tools_dir / "unhwp.exe"
        if local_tool.exists():
            return local_tool

        resolved = shutil.which("unhwp")
        return Path(resolved) if resolved else None

    def _find_tesseract(self) -> Path | None:
        candidates = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Tesseract-OCR" / "tesseract.exe",
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate

        resolved = shutil.which("tesseract")
        return Path(resolved) if resolved else None

    def _find_tessdata_dir(self) -> Path | None:
        local_dir = self.paths.tools_dir / "tessdata"
        if local_dir.exists():
            return local_dir
        return None

    def _extract_pptx_ocr(self, source_path: Path) -> tuple[str, str, list[str]]:
        tesseract = self._find_tesseract()
        if tesseract is None:
            return "", "", ["Image-only content detected but Tesseract OCR is not installed or not found."]

        try:
            from pptx import Presentation
        except ImportError:
            return "", "", ["Image-only content detected but python-pptx is unavailable for OCR extraction."]

        presentation = Presentation(str(source_path))
        markdown_sections: list[str] = []
        plain_sections: list[str] = []
        warnings: list[str] = []
        extracted_any = False

        temp_path = self._create_temp_dir("ocr-pptx")
        try:
            for slide_index, slide in enumerate(presentation.slides, start=1):
                image_paths: list[Path] = []
                for image_index, shape in enumerate(slide.shapes, start=1):
                    image = getattr(shape, "image", None)
                    if image is None:
                        continue
                    extension = image.ext or "png"
                    image_path = temp_path / f"slide-{slide_index:03d}-{image_index:03d}.{extension}"
                    image_path.write_bytes(image.blob)
                    image_paths.append(image_path)

                slide_text_parts: list[str] = []
                for image_path in image_paths:
                    ocr_text = self._run_tesseract_ocr(tesseract, image_path, warnings)
                    normalized = normalize_text(ocr_text)
                    if normalized:
                        slide_text_parts.append(ocr_text.strip())

                if slide_text_parts:
                    extracted_any = True
                    slide_heading = f"Slide {slide_index}"
                    slide_text = "\n\n".join(part for part in slide_text_parts if part)
                    markdown_sections.append(f"### {slide_heading}\n\n{slide_text}")
                    plain_sections.append(slide_heading)
                    plain_sections.append(slide_text)

            if not extracted_any:
                warnings.append("Image-only content detected. Local OCR ran but extracted no text.")
                return "", "", warnings

            markdown = "\n\n".join(markdown_sections).strip()
            plain_text = "\n".join(part for part in plain_sections if part).strip()
            return markdown, plain_text, warnings
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def _extract_pdf_ocr(self, source_path: Path, page_numbers: list[int]) -> tuple[dict[int, str], list[str]]:
        tesseract = self._find_tesseract()
        if tesseract is None:
            return {}, ["PDF OCR requires Tesseract, but it was not found."]

        try:
            import pypdfium2 as pdfium
        except ImportError:
            return {}, ["PDF OCR requires pypdfium2, but it is not installed."]

        warnings: list[str] = []
        page_text: dict[int, str] = {}
        temp_path = self._create_temp_dir("ocr-pdf")
        document = pdfium.PdfDocument(str(source_path))
        try:
            for page_index in page_numbers:
                zero_based = page_index - 1
                if zero_based < 0 or zero_based >= len(document):
                    continue
                page = document[zero_based]
                bitmap = page.render(scale=3.0)
                image = bitmap.to_pil()
                image_path = temp_path / f"page-{page_index:03d}.png"
                image.save(image_path)
                text = self._extract_image_ocr(image_path, tesseract, warnings)
                if text:
                    page_text[page_index] = text
            return page_text, warnings
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def _extract_slide_body_blocks(
        self,
        slide: object,
        slide_index: int,
        title_shape_id: int | None,
        tables: list[TableData],
    ) -> list[str]:
        body_blocks: list[str] = []
        table_index = 1
        for shape in getattr(slide, "shapes", []):
            if getattr(shape, "shape_id", None) == title_shape_id:
                continue
            extracted_blocks = self._extract_blocks_from_shape(shape)
            for block in extracted_blocks:
                if block.startswith("| "):
                    table_name = f"Slide {slide_index} Table {table_index}"
                    rows = self._parse_markdown_table(block)
                    if rows:
                        tables.append(TableData(name=table_name, rows=rows))
                        table_index += 1
                body_blocks.append(block)
        return body_blocks

    def _extract_blocks_from_shape(self, shape: object) -> list[str]:
        blocks: list[str] = []

        if getattr(shape, "shape_type", None) is not None and str(getattr(shape, "shape_type", "")) == "GROUP":
            for subshape in getattr(shape, "shapes", []):
                blocks.extend(self._extract_blocks_from_shape(subshape))
            return blocks

        if getattr(shape, "has_text_frame", False):
            text = self._extract_shape_text(shape)
            if text:
                blocks.append(text)

        if getattr(shape, "has_table", False):
            rows: list[list[str]] = []
            for row in shape.table.rows:
                row_cells = [self._stringify_cell(cell.text) for cell in row.cells]
                if any(cell for cell in row_cells):
                    rows.append(row_cells)
            if rows:
                width = max(len(row) for row in rows)
                normalized_rows = [self._normalize_row(row, width) for row in rows]
                blocks.append(self._markdown_table(normalized_rows).strip())

        return blocks

    def _extract_shape_text(self, shape: object | None) -> str:
        if shape is None or not getattr(shape, "has_text_frame", False):
            return ""

        lines: list[str] = []
        for paragraph in shape.text_frame.paragraphs:
            text = "".join(run.text for run in paragraph.runs).strip()
            if not text:
                continue
            level = max(int(getattr(paragraph, "level", 0)), 0)
            prefix = "- " if level == 0 else f"{'  ' * level}- "
            if len(shape.text_frame.paragraphs) == 1 and level == 0:
                lines.append(text)
            else:
                lines.append(f"{prefix}{text}")

        return "\n".join(lines).strip()

    def _extract_slide_notes(self, slide: object) -> str:
        notes_slide = getattr(slide, "notes_slide", None)
        if notes_slide is None:
            return ""

        texts: list[str] = []
        for shape in getattr(notes_slide, "shapes", []):
            if not getattr(shape, "has_text_frame", False):
                continue
            text = self._extract_shape_text(shape)
            if not text:
                continue
            lowered = normalize_text(text)
            if lowered in {"click to edit master text styles", "click to edit notes"}:
                continue
            texts.append(text)
        return "\n".join(texts).strip()

    def _extract_slide_ocr(self, slide: object, slide_index: int) -> tuple[str, str, list[str]]:
        tesseract = self._find_tesseract()
        if tesseract is None:
            return "", "", ["Image-only content detected but Tesseract OCR is not installed or not found."]

        warnings: list[str] = []
        markdown_parts: list[str] = []
        plain_parts: list[str] = []
        image_shapes = [shape for shape in getattr(slide, "shapes", []) if getattr(shape, "image", None) is not None]
        if not image_shapes:
            return "", "", warnings

        temp_path = self._create_temp_dir(f"ocr-slide-{slide_index}")
        try:
            for image_index, shape in enumerate(image_shapes, start=1):
                image = getattr(shape, "image", None)
                if image is None:
                    continue
                extension = image.ext or "png"
                image_path = temp_path / f"slide-{slide_index:03d}-{image_index:03d}.{extension}"
                image_path.write_bytes(image.blob)
                ocr_text = self._extract_image_ocr(image_path, tesseract, warnings)
                if ocr_text:
                    markdown_parts.append(ocr_text)
                    plain_parts.append(ocr_text)

            return "\n\n".join(markdown_parts).strip(), "\n".join(plain_parts).strip(), warnings
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)

    def _extract_image_ocr(self, image_path: Path, tesseract: Path, warnings: list[str]) -> str:
        preprocessed_path = self._prepare_ocr_image(image_path)
        candidate_path = preprocessed_path or image_path
        ocr_text = self._run_tesseract_ocr(tesseract, candidate_path, warnings)
        if not normalize_text(ocr_text):
            return ""
        cleaned = self._clean_ocr_text(ocr_text)
        return cleaned if normalize_text(cleaned) else ""

    def _prepare_ocr_image(self, image_path: Path) -> Path | None:
        try:
            import cv2
            import numpy as np
        except ImportError:
            try:
                from PIL import Image, ImageFilter, ImageOps
            except ImportError:
                return None

            try:
                image = Image.open(image_path).convert("L")
                image = ImageOps.autocontrast(image)
                image = image.resize((image.width * 2, image.height * 2))
                image = image.filter(ImageFilter.SHARPEN)
                output_path = image_path.with_name(f"{image_path.stem}-prep.png")
                image.save(output_path)
                return output_path
            except Exception:
                return None

        try:
            raw_bytes = np.fromfile(str(image_path), dtype=np.uint8)
            image = cv2.imdecode(raw_bytes, cv2.IMREAD_UNCHANGED)
            if image is None:
                return None

            if len(image.shape) == 3 and image.shape[2] == 4:
                alpha = image[:, :, 3] / 255.0
                rgb = image[:, :, :3].astype("float32")
                white = np.full_like(rgb, 255.0)
                image = (rgb * alpha[..., None] + white * (1.0 - alpha[..., None])).astype("uint8")

            if len(image.shape) == 3:
                image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

            image = cv2.normalize(image, None, 0, 255, cv2.NORM_MINMAX)
            image = cv2.resize(image, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
            image = cv2.GaussianBlur(image, (3, 3), 0)
            _, image = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            image = cv2.copyMakeBorder(image, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
            output_path = image_path.with_name(f"{image_path.stem}-prep.png")
            encoded, buffer = cv2.imencode(".png", image)
            if not encoded:
                return None
            buffer.tofile(str(output_path))
            return output_path
        except Exception:
            return None

    def _run_tesseract_ocr(self, tesseract: Path, image_path: Path, warnings: list[str]) -> str:
        tessdata_dir = self._find_tessdata_dir()
        best_text = ""
        best_score = -1.0
        for language, psm in self._ocr_candidates():
            tsv_text, tsv_error = self._run_tesseract_tsv(
                tesseract=tesseract,
                image_path=image_path,
                language=language,
                psm=psm,
                tessdata_dir=tessdata_dir,
            )
            if tsv_text:
                score = self._score_ocr_text(tsv_text)
                if score > best_score:
                    best_text = tsv_text
                    best_score = score
                continue
            if tsv_error and "Failed loading language" not in tsv_error and "Error opening data file" not in tsv_error:
                warnings.append(f"Tesseract OCR warning for {image_path.name}: {tsv_error}")
                return ""

            plain_text, plain_error = self._run_tesseract_plain(
                tesseract=tesseract,
                image_path=image_path,
                language=language,
                psm=psm,
                tessdata_dir=tessdata_dir,
            )
            if plain_text:
                score = self._score_ocr_text(plain_text)
                if score > best_score:
                    best_text = plain_text
                    best_score = score
                continue
            if plain_error and "Failed loading language" not in plain_error and "Error opening data file" not in plain_error:
                warnings.append(f"Tesseract OCR warning for {image_path.name}: {plain_error}")
                return ""

        if best_text:
            return best_text

        warnings.append("Tesseract OCR is installed, but required language data was not found for Korean OCR.")
        return ""

    def _ocr_candidates(self) -> list[tuple[str, str]]:
        return [
            ("script/Hangul", "6"),
            ("script/Hangul", "4"),
            ("script/Hangul", "11"),
            ("kor", "6"),
            ("kor", "11"),
            ("kor+eng", "6"),
            ("eng", "6"),
        ]

    def _run_tesseract_tsv(
        self,
        tesseract: Path,
        image_path: Path,
        language: str,
        psm: str,
        tessdata_dir: Path | None,
    ) -> tuple[str, str]:
        command = self._build_tesseract_command(
            tesseract=tesseract,
            image_path=image_path,
            language=language,
            psm=psm,
            tessdata_dir=tessdata_dir,
            output_kind="tsv",
        )
        completed = subprocess.run(command, capture_output=True, check=False)
        if completed.returncode != 0:
            return "", self._decode_output(completed.stderr) or self._decode_output(completed.stdout)

        text = self._build_text_from_tsv(self._decode_output(completed.stdout))
        cleaned = self._clean_ocr_text(text)
        return cleaned, ""

    def _run_tesseract_plain(
        self,
        tesseract: Path,
        image_path: Path,
        language: str,
        psm: str,
        tessdata_dir: Path | None,
    ) -> tuple[str, str]:
        command = self._build_tesseract_command(
            tesseract=tesseract,
            image_path=image_path,
            language=language,
            psm=psm,
            tessdata_dir=tessdata_dir,
            output_kind=None,
        )
        completed = subprocess.run(command, capture_output=True, check=False)
        if completed.returncode != 0:
            return "", self._decode_output(completed.stderr) or self._decode_output(completed.stdout)

        text = self._decode_output(completed.stdout)
        cleaned = self._clean_ocr_text(text)
        return cleaned, ""

    def _build_tesseract_command(
        self,
        tesseract: Path,
        image_path: Path,
        language: str,
        psm: str,
        tessdata_dir: Path | None,
        output_kind: str | None,
    ) -> list[str]:
        command = [
            str(tesseract),
            str(image_path.resolve()),
            "stdout",
            "-l",
            language,
            "--psm",
            psm,
            "-c",
            "preserve_interword_spaces=1",
        ]
        if tessdata_dir is not None and self._should_use_local_tessdata(tessdata_dir, language):
            command.extend(["--tessdata-dir", str(tessdata_dir.resolve())])
        if output_kind:
            command.append(output_kind)
        return command

    def _build_text_from_tsv(self, tsv_output: str) -> str:
        if not tsv_output.strip():
            return ""

        rows: list[dict[str, str]] = []
        headers: list[str] = []
        for index, line in enumerate(tsv_output.splitlines()):
            parts = line.split("\t")
            if index == 0:
                headers = parts
                continue
            if headers and len(parts) == len(headers):
                rows.append(dict(zip(headers, parts)))

        line_map: dict[tuple[int, int, int, int], list[dict[str, str]]] = {}
        for row in rows:
            if row.get("level") != "5":
                continue
            token = (row.get("text") or "").strip()
            if not token:
                continue
            try:
                confidence = float(row.get("conf", "-1"))
            except ValueError:
                confidence = -1.0
            if confidence < 25:
                continue
            key = (
                int(row.get("block_num", "0")),
                int(row.get("par_num", "0")),
                int(row.get("line_num", "0")),
                int(row.get("page_num", "0")),
            )
            line_map.setdefault(key, []).append(row)

        lines: list[str] = []
        for key in sorted(line_map.keys()):
            line_rows = sorted(line_map[key], key=lambda item: int(item.get("left", "0")))
            line_text = self._assemble_tsv_line(line_rows)
            if line_text:
                lines.append(line_text)
        return "\n".join(lines).strip()

    def _assemble_tsv_line(self, line_rows: list[dict[str, str]]) -> str:
        if not line_rows:
            return ""

        confidences: list[float] = []
        for row in line_rows:
            try:
                confidences.append(float(row.get("conf", "-1")))
            except ValueError:
                continue
        avg_confidence = (sum(confidences) / len(confidences)) if confidences else 0.0
        if avg_confidence < 55:
            return ""

        parts: list[str] = []
        previous: dict[str, str] | None = None
        for row in line_rows:
            token = self._normalize_ocr_token((row.get("text") or "").strip())
            if not token:
                continue
            if previous is not None and self._should_insert_space(previous, row, parts[-1], token):
                parts.append(" ")
            parts.append(token)
            previous = row

        return "".join(parts).strip()

    def _should_insert_space(
        self,
        previous_row: dict[str, str],
        current_row: dict[str, str],
        previous_text: str,
        current_text: str,
    ) -> bool:
        if not previous_text or not current_text:
            return False
        if previous_text.endswith(("'", '"', "“", "‘", "(", "[")):
            return False
        if current_text.startswith(("'", '"', "”", "’", ")", "]", ",", ".", ":", ";", "!", "?")):
            return False

        previous_left = int(previous_row.get("left", "0"))
        previous_width = int(previous_row.get("width", "0"))
        current_left = int(current_row.get("left", "0"))
        current_height = int(current_row.get("height", "0"))
        previous_height = int(previous_row.get("height", "0"))
        gap = max(current_left - (previous_left + previous_width), 0)
        avg_height = max((previous_height + current_height) / 2.0, 1.0)

        if self._is_short_hangul_token(previous_text) and self._is_short_hangul_token(current_text):
            return gap > (avg_height * 0.33)
        if self._is_hangul_token(previous_text) and self._is_single_hangul_token(current_text):
            return gap > (avg_height * 0.33)
        if self._is_single_hangul_token(previous_text) and self._is_hangul_token(current_text):
            return gap > (avg_height * 0.33)
        return gap > (avg_height * 0.22)

    def _has_required_language_files(self, tessdata_dir: Path, language: str) -> bool:
        parts = language.split("+")
        for part in parts:
            if "/" in part:
                continue
            if not (tessdata_dir / f"{part}.traineddata").exists():
                return False
        return True

    def _should_use_local_tessdata(self, tessdata_dir: Path, language: str) -> bool:
        if "/" in language:
            return False
        return self._has_required_language_files(tessdata_dir, language)

    def _clean_ocr_text(self, text: str) -> str:
        cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = cleaned.replace("“", "'").replace("”", "'").replace("‘", "'").replace("’", "'").replace("`", "'")
        cleaned = re.sub(r"[ \t]+", " ", cleaned)
        cleaned = re.sub(r" ?([:;,.!?])", r"\1", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        lines = [line.strip() for line in cleaned.splitlines()]
        filtered_lines = [line for line in lines if self._is_meaningful_ocr_line(line)]
        return "\n".join(filtered_lines).strip()

    def _is_meaningful_ocr_line(self, line: str) -> bool:
        if not line:
            return False
        hangul_count = len(re.findall(r"[가-힣]", line))
        alpha_count = len(re.findall(r"[A-Za-z]", line))
        digit_count = len(re.findall(r"\d", line))
        symbol_count = len(re.findall(r"[^가-힣A-Za-z0-9\s]", line))
        if hangul_count < 5 and alpha_count == 0 and digit_count == 0:
            return False
        if hangul_count < 8 and symbol_count > 0 and alpha_count == 0 and digit_count == 0:
            return False
        if digit_count >= 2 and symbol_count >= max(hangul_count, alpha_count, 1):
            return False
        if hangul_count > 0 and symbol_count > max(3, hangul_count // 2):
            return False
        if hangul_count >= 4:
            return True
        if alpha_count >= 4 and hangul_count == 0:
            return True
        if hangul_count == 0 and alpha_count < 4:
            return False
        if digit_count >= 6 and hangul_count == 0 and alpha_count == 0:
            return False
        return symbol_count < max(hangul_count + alpha_count, 2)

    def _score_ocr_text(self, text: str) -> float:
        if not text.strip():
            return -1.0
        hangul_count = len(re.findall(r"[가-힣]", text))
        alpha_count = len(re.findall(r"[A-Za-z]", text))
        symbol_count = len(re.findall(r"[^가-힣A-Za-z0-9\s]", text))
        line_count = max(len([line for line in text.splitlines() if line.strip()]), 1)
        return (hangul_count * 3.0) + alpha_count - (symbol_count * 0.5) + (line_count * 0.2)

    def _normalize_ocr_token(self, token: str) -> str:
        token = token.strip()
        token = token.replace("“", "'").replace("”", "'").replace("‘", "'").replace("’", "'").replace("`", "'")
        token = re.sub(r"\s+", "", token)
        return token

    def _is_hangul_token(self, text: str) -> bool:
        compact = re.sub(r"[^가-힣]", "", text)
        return bool(compact)

    def _is_single_hangul_token(self, text: str) -> bool:
        compact = re.sub(r"[^가-힣]", "", text)
        return len(compact) == 1

    def _is_short_hangul_token(self, text: str) -> bool:
        compact = re.sub(r"[^가-힣]", "", text)
        return 0 < len(compact) <= 2

    def _parse_markdown_table(self, block: str) -> list[list[str]]:
        rows: list[list[str]] = []
        for index, line in enumerate(block.splitlines()):
            stripped = line.strip()
            if not stripped.startswith("|"):
                continue
            if index == 1 and set(stripped.replace("|", "").replace(" ", "")) == {"-"}:
                continue
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            rows.append(cells)
        return rows

    def _create_temp_dir(self, label: str) -> Path:
        temp_root = self.paths.eval_dir / "_tmp"
        temp_root.mkdir(parents=True, exist_ok=True)
        temp_dir = temp_root / f"{label}-{uuid4().hex}"
        temp_dir.mkdir(parents=True, exist_ok=True)
        return temp_dir

    def _decode_output(self, data: bytes | None) -> str:
        if not data:
            return ""
        return data.decode("utf-8", errors="ignore").strip() or data.decode("cp949", errors="ignore").strip()
