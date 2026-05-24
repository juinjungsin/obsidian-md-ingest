from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .config import AppPaths, MAX_INPUT_FILE_SIZE_BYTES, MAX_INPUT_FILE_SIZE_MB, TEXT_ENCODING
from .converters import ConversionError, ConversionResult, ConverterRouter
from .evaluation import FileEvaluation, score_text_fidelity, write_eval_report
from .renderers import OutputRenderer, RenderedArtifact
from .utils import sanitize_filename, sha256_file


LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int, str], None]


@dataclass
class IngestSummary:
    total: int = 0
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    oversized: int = 0
    dry_run: bool = False
    evaluations: list[FileEvaluation] | None = None
    completed_hashes: list[str] | None = None


class IngestService:
    DEFAULT_THRESHOLD = 0.97
    MAX_FILE_SIZE_BYTES = MAX_INPUT_FILE_SIZE_BYTES
    MAX_FILE_SIZE_MB = MAX_INPUT_FILE_SIZE_MB

    def __init__(self, paths: AppPaths):
        self.paths = paths
        self.paths.ensure()
        self.router = ConverterRouter(paths)
        self.renderer = OutputRenderer(paths)

    def list_pending_files(self, formats: set[str] | None = None) -> list[Path]:
        files = [
            path
            for path in self.paths.ingest_dir.iterdir()
            if path.is_file()
            and self.router.supports(path)
            and self._is_within_size_limit(path)
        ]
        return sorted(files, key=lambda item: (item.stat().st_size, item.name.lower()))

    def list_oversized_files(self, formats: set[str] | None = None) -> list[Path]:
        files = [
            path
            for path in self.paths.ingest_dir.iterdir()
            if path.is_file()
            and self.router.supports(path)
            and not self._is_within_size_limit(path)
        ]
        return sorted(files, key=lambda item: (-item.stat().st_size, item.name.lower()))

    def run(
        self,
        log: LogFn,
        progress: ProgressFn | None = None,
        formats: set[str] | None = None,
        dry_run: bool = False,
        evaluate: bool = True,
        threshold: float = DEFAULT_THRESHOLD,
        reference_overrides: dict[str, str] | None = None,
    ) -> IngestSummary:
        log = self._build_run_logger(log)
        log(
            f"Run started. dry_run={dry_run}, formats={','.join(sorted(formats or {'md'}))}, evaluate={evaluate}"
        )
        summary = IngestSummary(dry_run=dry_run, evaluations=[], completed_hashes=[])
        manifest = self._load_manifest()
        requested_formats = formats or {"md"}
        pending_files = self.list_pending_files(requested_formats)
        oversized_files = self.list_oversized_files(requested_formats)
        reference_overrides = reference_overrides or {}
        summary.total = len(pending_files)
        summary.oversized = len(oversized_files)

        if not pending_files:
            if oversized_files:
                log(
                    f"No eligible files found. {len(oversized_files)} supported file(s) exceed the {self.MAX_FILE_SIZE_MB}MB limit."
                )
            else:
                log("No supported files found in ingest.")
            if progress is not None:
                progress(0, 0, "")
            return summary

        if oversized_files:
            log(
                f"Skipped {len(oversized_files)} oversized file(s). Max size is {self.MAX_FILE_SIZE_MB}MB per file."
            )
            for path in oversized_files:
                log(f"Oversized: {path.name} ({self._format_megabytes(path.stat().st_size):.2f} MB)")

        if progress is not None:
            progress(0, summary.total, "")

        completed_count = 0
        for source_path in pending_files:
            if progress is not None:
                progress(completed_count, summary.total, source_path.name)
            source_hash = sha256_file(source_path)
            existing = manifest.get(source_hash)
            if not dry_run and self._selected_outputs_exist(existing, requested_formats):
                summary.skipped += 1
                log(f"Skipped {source_path.name} (requested outputs already exist).")
                completed_count += 1
                if progress is not None:
                    progress(completed_count, summary.total, source_path.name)
                continue

            try:
                log(f"Converting {source_path.name} ...")
                result = self.router.convert(source_path)
                output_stem = self._build_output_stem(source_path, requested_formats, dry_run)
                artifacts = self.renderer.render_all(
                    source_path=source_path,
                    source_hash=source_hash,
                    result=result,
                    output_stem=output_stem,
                    formats=requested_formats,
                    dry_run=dry_run,
                )
                self._sync_assets(result, output_stem, dry_run)
                if not dry_run:
                    manifest[source_hash] = {
                        "source_path": str(source_path),
                        "outputs": {
                            output_format: str(artifact.output_path)
                            for output_format, artifact in artifacts.items()
                            if artifact.output_path is not None
                        },
                        "converted_at": self._now_iso(),
                        "converter": result.converter,
                    }
                summary.processed += 1
                if not dry_run and summary.completed_hashes is not None:
                    summary.completed_hashes.append(source_hash)
                self._log_artifacts(log, source_path.name, artifacts, dry_run, result.converter)
                for warning in result.warnings:
                    log(f"Warning for {source_path.name}: {warning}")
                if evaluate:
                    reference_text = reference_overrides.get(str(source_path)) or result.plain_text or result.markdown
                    file_eval = self._evaluate_outputs(source_path.name, artifacts, reference_text, threshold)
                    summary.evaluations.append(file_eval)
                    self._log_evaluation(log, file_eval)
            except ConversionError as exc:
                summary.failed += 1
                if not dry_run:
                    self._copy_failed_source(source_path)
                log(f"Failed {source_path.name}: {exc}")
            except Exception as exc:  # noqa: BLE001
                summary.failed += 1
                if not dry_run:
                    self._copy_failed_source(source_path)
                log(f"Unexpected error for {source_path.name}: {exc}")
            finally:
                completed_count += 1
                if progress is not None:
                    progress(completed_count, summary.total, source_path.name)

        if not dry_run:
            self._save_manifest(manifest)
        if evaluate and summary.evaluations:
            report_name = "dry-run-report.md" if dry_run else "latest-report.md"
            write_eval_report(self.paths.eval_dir / report_name, summary.evaluations)
        log(
            f"Run finished. dry_run={summary.dry_run}, total={summary.total}, processed={summary.processed}, "
            f"skipped={summary.skipped}, failed={summary.failed}, oversized={summary.oversized}"
        )
        return summary

    def _build_run_logger(self, log: LogFn) -> LogFn:
        log_path = self.paths.log_dir / f"{datetime.now().strftime('%Y%m%d')}변환log.txt"

        def wrapped(message: str) -> None:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            line = f"[{timestamp}] {message}"
            with log_path.open("a", encoding=TEXT_ENCODING) as handle:
                handle.write(line + "\n")
            log(message)

        return wrapped

    def _build_output_stem(self, source_path: Path, formats: set[str], dry_run: bool) -> str:
        base_name = sanitize_filename(source_path.stem)
        if dry_run:
            return base_name
        candidate = base_name
        counter = 2
        while self._stem_in_use(candidate, formats):
            candidate = f"{base_name}-{counter}"
            counter += 1
        return candidate

    def _stem_in_use(self, candidate: str, formats: set[str]) -> bool:
        for output_format in formats:
            if self.renderer.output_path_for(output_format, candidate).exists():
                return True
        return False

    def _copy_failed_source(self, source_path: Path) -> None:
        failed_target = self.paths.failed_dir / source_path.name
        if failed_target.exists():
            failed_target = self.paths.failed_dir / f"{source_path.stem}-{int(datetime.now().timestamp())}{source_path.suffix}"
        shutil.copy2(source_path, failed_target)

    def _load_manifest(self) -> dict[str, dict[str, str]]:
        if not self.paths.manifest_path.exists():
            return {}

        try:
            return json.loads(self.paths.manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def _save_manifest(self, manifest: dict[str, dict[str, str]]) -> None:
        self.paths.manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding=TEXT_ENCODING,
        )

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).astimezone().isoformat()

    def _sync_assets(self, result: ConversionResult, output_stem: str, dry_run: bool) -> None:
        if dry_run or not result.asset_dir or not result.asset_dir.exists():
            return

        target_asset_dir = self.paths.assets_dir / output_stem
        if target_asset_dir.exists():
            shutil.rmtree(target_asset_dir)
        shutil.copytree(result.asset_dir, target_asset_dir)

    def _selected_outputs_exist(self, manifest_entry: dict[str, object] | None, formats: set[str]) -> bool:
        if not manifest_entry:
            return False
        outputs = manifest_entry.get("outputs")
        if not isinstance(outputs, dict):
            return False
        for output_format in formats:
            output_path = outputs.get(output_format)
            if not output_path or not Path(str(output_path)).exists():
                return False
        return True


    def _evaluate_outputs(
        self,
        source_name: str,
        artifacts: dict[str, RenderedArtifact],
        reference_text: str,
        threshold: float,
    ) -> FileEvaluation:
        evaluation = FileEvaluation(source_name=source_name, threshold=threshold)
        for output_format, artifact in artifacts.items():
            score = score_text_fidelity(reference_text, artifact.evaluation_text, threshold)
            score.output_format = output_format
            evaluation.by_format.append(score)
        return evaluation

    def _log_artifacts(
        self,
        log: LogFn,
        source_name: str,
        artifacts: dict[str, RenderedArtifact],
        dry_run: bool,
        converter: str,
    ) -> None:
        mode = "Planned" if dry_run else "Created"
        outputs = ", ".join(sorted(artifacts.keys()))
        log(f"{mode} outputs for {source_name}: {outputs} via {converter}.")

    def _log_evaluation(self, log: LogFn, evaluation: FileEvaluation) -> None:
        for item in evaluation.by_format:
            state = "PASS" if item.passed else "FAIL"
            log(
                f"Eval {evaluation.source_name} [{item.output_format}] {state} "
                f"score={item.score:.2%} token_recall={item.token_recall:.2%} sequence_ratio={item.sequence_ratio:.2%}"
            )

    def _is_within_size_limit(self, path: Path) -> bool:
        return path.stat().st_size <= self.MAX_FILE_SIZE_BYTES

    def _format_megabytes(self, size_bytes: int) -> float:
        return size_bytes / (1024 * 1024)
