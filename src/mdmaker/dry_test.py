from __future__ import annotations

from pathlib import Path
from typing import Callable
import shutil

from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches

from .config import TEXT_ENCODING
from .config import AppPaths
from .ingest import IngestService, IngestSummary

LogFn = Callable[[str], None]


def run_synthetic_dry_test(formats: set[str], threshold: float, log: LogFn) -> IngestSummary:
    runtime_root = Path.cwd() / "state" / "drytest-runtime"
    if runtime_root.exists():
        shutil.rmtree(runtime_root)
    runtime_root.mkdir(parents=True, exist_ok=True)

    try:
        paths = AppPaths.from_root(runtime_root)
        paths.ensure()
        references = _create_fixtures(paths.ingest_dir, log)
        service = IngestService(paths)
        summary = service.run(
            log=log,
            formats=formats,
            dry_run=True,
            evaluate=True,
            threshold=threshold,
            reference_overrides=references,
        )
        return summary
    finally:
        if runtime_root.exists():
            shutil.rmtree(runtime_root, ignore_errors=True)


def _create_fixtures(ingest_dir: Path, log: LogFn) -> dict[str, str]:
    references: dict[str, str] = {}

    html_path = ingest_dir / "dry-test-page.html"
    html_reference = "Quarterly Review Overview Revenue increased to 125 Product Value A 10 B 12"
    html_path.write_text(
        """
        <html>
          <body>
            <h1>Quarterly Review</h1>
            <p>Overview</p>
            <ul><li>Revenue increased to 125</li></ul>
            <table>
              <tr><th>Product</th><th>Value</th></tr>
              <tr><td>A</td><td>10</td></tr>
              <tr><td>B</td><td>12</td></tr>
            </table>
          </body>
        </html>
        """.strip(),
        encoding=TEXT_ENCODING,
    )
    references[str(html_path)] = html_reference

    xlsx_path = ingest_dir / "dry-test-sheet.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Plan"
    sheet.append(["Item", "Owner", "Status"])
    sheet.append(["Parser", "Kim", "Ready"])
    sheet.append(["Renderer", "Lee", "Blocked"])
    workbook.create_sheet("Numbers")
    second = workbook["Numbers"]
    second.append(["Quarter", "Amount"])
    second.append(["Q1", 120])
    second.append(["Q2", 130])
    workbook.save(xlsx_path)
    references[str(xlsx_path)] = "Plan Item Owner Status Parser Kim Ready Renderer Lee Blocked Numbers Quarter Amount Q1 120 Q2 130"

    docx_path = ingest_dir / "dry-test-doc.docx"
    try:
        from docx import Document

        document = Document()
        document.add_heading("Project Brief", 1)
        document.add_paragraph("Alpha release is planned for June.")
        document.add_paragraph("Checklist item one")
        document.add_paragraph("Checklist item two")
        document.save(docx_path)
        references[str(docx_path)] = "Project Brief Alpha release is planned for June Checklist item one Checklist item two"
    except ImportError:
        log("Skipping DOCX dry fixture because python-docx is not installed.")

    pptx_path = ingest_dir / "dry-test-slides.pptx"
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "Roadmap"
    body = slide.placeholders[1].text_frame
    body.text = "Phase 1"
    paragraph = body.add_paragraph()
    paragraph.text = "Phase 2"
    textbox = slide.shapes.add_textbox(Inches(1), Inches(4), Inches(6), Inches(1.5))
    textbox.text_frame.text = "Owner: Team A"
    presentation.save(pptx_path)
    references[str(pptx_path)] = "Roadmap Phase 1 Phase 2 Owner Team A"

    log(f"Created {len(references)} synthetic dry-test fixture(s).")
    return references
