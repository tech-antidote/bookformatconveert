"""Shared data model for conversion engines and the writer."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class BookConvertError(Exception):
    """Fatal error for a single book; the CLI catches it and continues the batch."""


@dataclass
class BookMeta:
    title: str
    author: str = ""
    language: str = ""
    identifier: str = ""


@dataclass
class Chapter:
    index: int  # 1-based reading order; 0 is reserved for front matter
    title: str
    markdown: str  # body only; the writer prepends frontmatter and the canonical H1
    source_ref: str  # e.g. "OEBPS/ch03.xhtml" or "pages 41-63"
    word_count: int = 0
    images: list[str] = field(default_factory=list)  # paths relative to book dir, e.g. "media/fig1.png"


@dataclass
class ConversionResult:
    meta: BookMeta
    chapters: list[Chapter]
    engine: str
    engine_version: str
    warnings: list[str] = field(default_factory=list)
    skipped: bool = False  # e.g. scanned PDF, DRM EPUB
    skip_reason: str = ""


class Engine(Protocol):
    name: str

    def convert(self, source: Path, media_dir: Path, verbose: bool = False) -> ConversionResult: ...
