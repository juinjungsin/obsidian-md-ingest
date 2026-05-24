from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path


WINDOWS_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1F]')
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}
FRONTMATTER_PATTERN = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
MARKDOWN_SYNTAX_PATTERN = re.compile(r"(^|\s)([#>*_`~-]+)", re.MULTILINE)
TOKEN_PATTERN = re.compile(r"\w+", re.UNICODE)
HTML_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sanitize_filename(value: str) -> str:
    sanitized = value.strip()
    sanitized = sanitized.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    sanitized = WINDOWS_INVALID_FILENAME_CHARS.sub("_", sanitized)
    sanitized = re.sub(r"\s+", " ", sanitized)
    sanitized = sanitized.rstrip(" .")
    if not sanitized:
        return "document"
    if sanitized.upper() in WINDOWS_RESERVED_NAMES:
        sanitized = f"_{sanitized}"
    return sanitized


def yaml_escape(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def strip_frontmatter(text: str) -> str:
    return FRONTMATTER_PATTERN.sub("", text, count=1)


def strip_markdown(text: str) -> str:
    text = strip_frontmatter(text)
    text = HTML_COMMENT_PATTERN.sub(" ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"`{1,3}", " ", text)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)
    text = MARKDOWN_SYNTAX_PATTERN.sub(" ", text)
    text = text.replace("|", " ")
    return normalize_text(text)


def normalize_text(text: str) -> str:
    return " ".join(TOKEN_PATTERN.findall(text.lower())).strip()


def tokenize(text: str) -> list[str]:
    return TOKEN_PATTERN.findall(normalize_text(text))


def multiset_recall(reference_text: str, candidate_text: str) -> float:
    reference_tokens = tokenize(reference_text)
    candidate_tokens = tokenize(candidate_text)
    if not reference_tokens:
        return 1.0
    reference_counts = Counter(reference_tokens)
    candidate_counts = Counter(candidate_tokens)
    overlap = sum(min(count, candidate_counts[token]) for token, count in reference_counts.items())
    return overlap / sum(reference_counts.values())
