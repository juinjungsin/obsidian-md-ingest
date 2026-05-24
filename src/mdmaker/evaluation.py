from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from .config import TEXT_ENCODING
from .utils import multiset_recall, normalize_text


@dataclass
class FormatEvaluation:
    output_format: str
    score: float
    token_recall: float
    sequence_ratio: float
    passed: bool


@dataclass
class FileEvaluation:
    source_name: str
    threshold: float
    by_format: list[FormatEvaluation] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(item.passed for item in self.by_format)


def score_text_fidelity(reference_text: str, candidate_text: str, threshold: float) -> FormatEvaluation:
    normalized_reference = normalize_text(reference_text)
    normalized_candidate = normalize_text(candidate_text)

    token_recall = multiset_recall(normalized_reference, normalized_candidate)
    sequence_ratio = SequenceMatcher(None, normalized_reference, normalized_candidate).ratio()
    score = (token_recall * 0.9) + (sequence_ratio * 0.1)

    return FormatEvaluation(
        output_format="",
        score=score,
        token_recall=token_recall,
        sequence_ratio=sequence_ratio,
        passed=score >= threshold,
    )


def write_eval_report(path: Path, evaluations: list[FileEvaluation]) -> None:
    lines: list[str] = ["# Fidelity Evaluation", ""]
    for evaluation in evaluations:
        state = "PASS" if evaluation.passed else "FAIL"
        lines.append(f"## {evaluation.source_name} [{state}]")
        lines.append(f"Threshold: {evaluation.threshold:.2%}")
        for item in evaluation.by_format:
            lines.append(
                f"- {item.output_format}: score={item.score:.2%}, token_recall={item.token_recall:.2%}, sequence_ratio={item.sequence_ratio:.2%}, passed={item.passed}"
            )
        lines.append("")

    path.write_text("\n".join(lines).rstrip() + "\n", encoding=TEXT_ENCODING)
