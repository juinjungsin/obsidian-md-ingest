from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import ttk

from .config import AppPaths, MAX_INPUT_FILE_SIZE_MB, UI_FONT_FAMILY, UI_MONO_FONT_FAMILY
from .ingest import IngestService, IngestSummary
from .utils import sha256_file


class MDMakerApp:
    def __init__(self, root: tk.Tk, app_paths: AppPaths):
        self.root = root
        self.paths = app_paths
        self.paths.ensure()
        self.ingest_service = IngestService(app_paths)
        self.log_queue: queue.Queue[object] = queue.Queue()
        self.ingest_running = False
        self.path_vars: list[tk.StringVar] = []
        self._mousewheel_target: tk.Widget | None = None
        self._mousewheel_bound = False
        self.hidden_ready_hashes: set[str] = set()

        self.root.title("MD Maker")
        self.root.geometry("1040x760")
        self.root.minsize(900, 640)
        self._configure_fonts()

        self._build_layout()
        self.refresh_file_list()
        self.root.after(150, self._drain_queue)

    def _configure_fonts(self) -> None:
        for font_name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont"):
            try:
                tkfont.nametofont(font_name).configure(family=UI_FONT_FAMILY, size=10)
            except tk.TclError:
                continue
        try:
            tkfont.nametofont("TkFixedFont").configure(family=UI_MONO_FONT_FAMILY, size=10)
        except tk.TclError:
            pass

    def _build_layout(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        container = ttk.Frame(self.root, padding=18)
        container.grid(sticky="nsew")
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)

        header = ttk.Frame(container)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)

        ttk.Label(header, text="MD Maker", font=(UI_FONT_FAMILY, 18, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            header,
            text="파일을 ingest 폴더에 넣고, 출력 형식을 선택한 뒤 변환 또는 드라이런 평가를 실행하세요.",
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(
            header,
            text=f"파일당 최대 용량은 {MAX_INPUT_FILE_SIZE_MB}MB이며, 처리 가능한 파일은 작은 것부터 순서대로 실행됩니다.",
        ).grid(row=2, column=0, sticky="w", pady=(4, 0))

        path_card = ttk.LabelFrame(container, text="Workspace")
        path_card.grid(row=1, column=0, sticky="ew", pady=(16, 14))
        path_card.columnconfigure(1, weight=1)

        self._readonly_path(path_card, 0, "Ingest", str(self.paths.ingest_dir))
        self._readonly_path(path_card, 1, "Markdown", str(self.paths.output_dir))
        self._readonly_path(path_card, 2, "CSV", str(self.paths.csv_dir))
        self._readonly_path(path_card, 3, "PDF", str(self.paths.pdf_dir))
        self._readonly_path(path_card, 4, "Eval", str(self.paths.eval_dir))
        self._readonly_path(path_card, 5, "Log", str(self.paths.log_dir))

        controls = ttk.Frame(container)
        controls.grid(row=2, column=0, sticky="nsew")
        controls.columnconfigure(0, weight=1)
        controls.columnconfigure(1, weight=1)
        controls.rowconfigure(2, weight=1)

        button_row = ttk.Frame(controls)
        button_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        for index in range(5):
            button_row.columnconfigure(index, weight=1)

        ttk.Button(button_row, text="Open Ingest Folder", command=self.open_ingest).grid(
            row=0, column=0, sticky="ew", padx=(0, 8)
        )
        ttk.Button(button_row, text="Refresh", command=self.refresh_file_list).grid(
            row=0, column=1, sticky="ew", padx=(0, 8)
        )
        self.ingest_button = ttk.Button(button_row, text="Ingest Ready Files", command=self.start_ingest)
        self.ingest_button.grid(row=0, column=2, sticky="ew", padx=(0, 8))
        self.dry_run_button = ttk.Button(button_row, text="Dry Run + Eval", command=self.start_dry_run)
        self.dry_run_button.grid(row=0, column=3, sticky="ew", padx=(0, 8))
        ttk.Button(button_row, text="Open Output Root", command=self.open_output).grid(
            row=0, column=4, sticky="ew"
        )

        options_row = ttk.LabelFrame(controls, text="Run Options")
        options_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        for index in range(5):
            options_row.columnconfigure(index, weight=1)

        self.md_var = tk.BooleanVar(value=True)
        self.csv_var = tk.BooleanVar(value=True)
        self.pdf_var = tk.BooleanVar(value=True)
        self.eval_var = tk.BooleanVar(value=True)

        ttk.Checkbutton(options_row, text="Markdown", variable=self.md_var, command=self.refresh_file_list).grid(
            row=0, column=0, sticky="w", padx=10, pady=8
        )
        ttk.Checkbutton(options_row, text="CSV", variable=self.csv_var, command=self.refresh_file_list).grid(
            row=0, column=1, sticky="w", padx=10, pady=8
        )
        ttk.Checkbutton(options_row, text="PDF", variable=self.pdf_var, command=self.refresh_file_list).grid(
            row=0, column=2, sticky="w", padx=10, pady=8
        )
        ttk.Checkbutton(options_row, text="Run Fidelity Eval", variable=self.eval_var).grid(
            row=0, column=3, sticky="w", padx=10, pady=8
        )
        ttk.Label(options_row, text="Threshold: 97%").grid(row=0, column=4, sticky="e", padx=10, pady=8)

        progress_frame = ttk.LabelFrame(controls, text="Progress")
        progress_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        progress_frame.columnconfigure(0, weight=1)
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_text_var = tk.StringVar(value="0%")
        self.progress_detail_var = tk.StringVar(value="Idle")
        ttk.Progressbar(
            progress_frame,
            orient="horizontal",
            mode="determinate",
            variable=self.progress_var,
            maximum=100,
        ).grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        ttk.Label(progress_frame, textvariable=self.progress_text_var).grid(row=0, column=1, sticky="e", padx=(0, 10))
        ttk.Label(progress_frame, textvariable=self.progress_detail_var).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 10)
        )

        file_frame = ttk.LabelFrame(controls, text="Ready To Ingest")
        file_frame.grid(row=3, column=0, sticky="nsew", padx=(0, 8))
        file_frame.columnconfigure(0, weight=1)
        file_frame.rowconfigure(0, weight=1)

        self.file_list = tk.Listbox(file_frame, font=(UI_MONO_FONT_FAMILY, 10))
        self.file_list.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)
        file_scrollbar = ttk.Scrollbar(file_frame, orient="vertical", command=self.file_list.yview)
        file_scrollbar.grid(row=0, column=1, sticky="ns", padx=(6, 10), pady=10)
        self.file_list.configure(yscrollcommand=file_scrollbar.set)
        self._bind_mousewheel(self.file_list)

        log_frame = ttk.LabelFrame(controls, text="Run Log")
        log_frame.grid(row=3, column=1, sticky="nsew", padx=(8, 0))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self.log_text = tk.Text(log_frame, wrap="word", height=24, state="disabled", font=(UI_MONO_FONT_FAMILY, 10))
        self.log_text.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)
        log_scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        log_scrollbar.grid(row=0, column=1, sticky="ns", padx=(6, 10), pady=10)
        self.log_text.configure(yscrollcommand=log_scrollbar.set)
        self._bind_mousewheel(self.log_text)

        footer_frame = ttk.Frame(container)
        footer_frame.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        footer_frame.columnconfigure(0, weight=1)

        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(footer_frame, textvariable=self.status_var).grid(row=0, column=0, sticky="w")
        ttk.Label(
            footer_frame,
            text="© 2026 실꾸답연구소. All Rights Reserved.",
        ).grid(row=1, column=0, sticky="e", pady=(6, 0))

    def _readonly_path(self, parent: ttk.LabelFrame, row: int, label: str, value: str) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=10, pady=(8 if row == 0 else 0, 8))
        path_var = tk.StringVar(value=value)
        self.path_vars.append(path_var)
        ttk.Entry(parent, textvariable=path_var, state="readonly").grid(
            row=row,
            column=1,
            sticky="ew",
            padx=(0, 10),
            pady=(8 if row == 0 else 0, 8),
        )

    def _bind_mousewheel(self, widget: tk.Widget) -> None:
        widget.bind("<Enter>", lambda _event, target=widget: self._set_mousewheel_target(target), add="+")
        widget.bind("<Leave>", lambda _event: self._set_mousewheel_target(None), add="+")
        if not self._mousewheel_bound:
            self.root.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
            self._mousewheel_bound = True

    def _set_mousewheel_target(self, widget: tk.Widget | None) -> None:
        self._mousewheel_target = widget

    def _on_mousewheel(self, event: tk.Event[tk.Widget]) -> str:
        widget = self._mousewheel_target
        if isinstance(widget, (tk.Listbox, tk.Text)):
            delta = int(-1 * (event.delta / 120))
            if delta != 0:
                widget.yview_scroll(delta, "units")
                return "break"
        return ""

    def refresh_file_list(self) -> None:
        selected_formats = set(self._selected_formats()) or {"md", "csv", "pdf"}
        pending_files = [
            path
            for path in self.ingest_service.list_pending_files(selected_formats)
            if sha256_file(path) not in self.hidden_ready_hashes
        ]
        oversized_files = self.ingest_service.list_oversized_files(selected_formats)
        self.file_list.delete(0, tk.END)

        for path in pending_files:
            size_mb = path.stat().st_size / (1024 * 1024)
            self.file_list.insert(tk.END, f"{path.name}  ({size_mb:.2f} MB)")

        supported = ", ".join(sorted(self.ingest_service.router.SUPPORTED_SUFFIXES))
        selected = ", ".join(sorted(selected_formats))
        self.status_var.set(
            f"{len(pending_files)} ready, {len(oversized_files)} oversized. Formats: {selected}. Max size: {MAX_INPUT_FILE_SIZE_MB}MB. Supported inputs: {supported}"
        )

    def open_ingest(self) -> None:
        os.startfile(self.paths.ingest_dir)  # type: ignore[attr-defined]

    def open_output(self) -> None:
        os.startfile(self.paths.root)  # type: ignore[attr-defined]

    def start_ingest(self) -> None:
        self._start_run(dry_run=False)

    def start_dry_run(self) -> None:
        self._start_run(dry_run=True)

    def _start_run(self, dry_run: bool) -> None:
        if self.ingest_running:
            return

        selected_formats = self._selected_formats()
        if not selected_formats:
            self._append_log("Select at least one output format.")
            return

        self.ingest_running = True
        self.ingest_button.state(["disabled"])
        self.dry_run_button.state(["disabled"])
        self._set_progress(0, 100, "Preparing queue...")
        mode = "dry-run eval" if dry_run else "manual ingest"
        self._append_log(f"Starting {mode}...")
        worker = threading.Thread(target=self._run_ingest_worker, args=(dry_run,), daemon=True)
        worker.start()

    def _run_ingest_worker(self, dry_run: bool) -> None:
        def log(message: str) -> None:
            self.log_queue.put(("log", message))

        def progress(done: int, total: int, current_name: str) -> None:
            self.log_queue.put(("progress", (done, total, current_name)))

        summary = self.ingest_service.run(
            log,
            progress=progress,
            formats=set(self._selected_formats()),
            dry_run=dry_run,
            evaluate=self.eval_var.get() or dry_run,
        )
        self.log_queue.put(("done", summary))

    def _drain_queue(self) -> None:
        try:
            processed = 0
            while processed < 25:
                event_type, payload = self.log_queue.get_nowait()
                if event_type == "log":
                    self._append_log(str(payload))
                elif event_type == "progress":
                    done, total, current_name = payload
                    self._set_progress(done, total, current_name)
                elif event_type == "done":
                    self._complete_run(payload)
                processed += 1
        except queue.Empty:
            pass
        finally:
            self.root.update_idletasks()
            self.root.after(60, self._drain_queue)

    def _complete_run(self, summary: IngestSummary) -> None:
        self.ingest_running = False
        self.ingest_button.state(["!disabled"])
        self.dry_run_button.state(["!disabled"])
        if not summary.dry_run and summary.completed_hashes:
            self.hidden_ready_hashes.update(summary.completed_hashes)
        self.refresh_file_list()
        self._append_log(
            f"Run finished. dry_run={summary.dry_run}, total={summary.total}, processed={summary.processed}, skipped={summary.skipped}, failed={summary.failed}, oversized={summary.oversized}"
        )
        if summary.evaluations:
            total = sum(len(item.by_format) for item in summary.evaluations)
            passed = sum(1 for item in summary.evaluations for fmt in item.by_format if fmt.passed)
            self._append_log(f"Eval summary: {passed}/{total} output checks passed.")
        self._set_progress(summary.total, summary.total, "Completed")

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _selected_formats(self) -> list[str]:
        formats: list[str] = []
        if self.md_var.get():
            formats.append("md")
        if self.csv_var.get():
            formats.append("csv")
        if self.pdf_var.get():
            formats.append("pdf")
        return formats

    def _set_progress(self, done: int, total: int, current_name: str) -> None:
        percent = 0.0 if total <= 0 else (done / total) * 100
        self.progress_var.set(percent)
        self.progress_text_var.set(f"{percent:.0f}%")
        if total <= 0:
            self.progress_detail_var.set("No eligible files")
            self.status_var.set("No eligible files")
            return
        if current_name:
            self.progress_detail_var.set(f"{done}/{total} - {current_name}")
        else:
            self.progress_detail_var.set(f"{done}/{total}")
        self.status_var.set(f"진행률 {percent:.0f}% - {self.progress_detail_var.get()}")


def run(root_path: Path) -> None:
    app_paths = AppPaths.from_root(root_path)
    root = tk.Tk()
    MDMakerApp(root, app_paths)
    root.mainloop()
