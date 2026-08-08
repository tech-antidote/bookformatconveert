"""Thin wrapper around the system pandoc binary.

The flag set is deliberate (verified against pandoc 3.9):
- `-f html` parses MathML natively into Math AST nodes,
- `-t gfm-tex_math_gfm` emits `$...$` / `$$...$$` instead of GitHub's
  ```` ```math ```` blocks, which generic markdown consumers don't render,
- `-raw_html` strips EPUB attribute-laden passthrough tags but keeps their
  text and link content,
- `--wrap=none` avoids hard-wrapping prose, which would fight RAG chunkers.
"""

from __future__ import annotations

import shutil
import subprocess

from .models import BookConvertError

PANDOC_ARGS = ["-f", "html", "-t", "gfm-tex_math_gfm-raw_html", "--wrap=none"]


def pandoc_version() -> str | None:
    """Return the pandoc version string, or None if pandoc is not installed."""
    if shutil.which("pandoc") is None:
        return None
    try:
        out = subprocess.run(
            ["pandoc", "--version"], capture_output=True, text=True, timeout=15, check=True
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    first = out.splitlines()[0] if out else ""
    return first.split()[-1] if first.startswith("pandoc") else first or None


def html_to_md(html: bytes) -> str:
    try:
        proc = subprocess.run(
            ["pandoc", *PANDOC_ARGS],
            input=html,
            capture_output=True,
            timeout=120,
        )
    except FileNotFoundError:
        raise BookConvertError("pandoc is not installed (required for EPUB conversion)")
    except subprocess.TimeoutExpired:
        raise BookConvertError("pandoc timed out converting a chapter (120s)")
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace").strip()[-500:]
        raise BookConvertError(f"pandoc failed (exit {proc.returncode}): {tail}")
    return proc.stdout.decode("utf-8", "replace")
