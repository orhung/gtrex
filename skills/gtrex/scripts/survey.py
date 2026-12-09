"""Survey a repository before gTrex is wired into it.  Reads only.

    python survey.py [ROOT] [--max-hits N]

Prints one JSON object on standard output:

``python``
    The version of the interpreter that runs this script, and whether gtrex
    1.4.9 supports it (3.10 to 3.14).
``gtrex``
    Whether a gtrex distribution is installed for this interpreter, and its
    version, as the installed package metadata says.  A ``src`` folder or a
    path entry can make the pipeline import another copy; what it imports
    is ``gtrex.__version__`` and ``gtrex.__file__``, printed from the
    pipeline's own folder and environment.
``dependency_files``
    Files that declare the project's dependencies, and whether each one
    already names gtrex.
``ci_files`` and ``test_dirs``
    Where a gate can go.
``llm_calls``, ``evidence_fields``, ``text_conversion``, ``gtrex_usage``
    Lines that look like a call to a language model, a field that carries a
    quotation or evidence, a conversion, cleaning or chunking of documents,
    and existing uses of gtrex.  Each hit is a file, a line number and the line.  These
    are leads to read, not findings.  Of a notebook (``.ipynb``) only the
    code cells are read, not its outputs: a hit also has ``cell``, the number
    of the cell counted from 1 over all cells, and ``line`` counts inside
    that cell.  A notebook that cannot be read as one is read line by line.

The JSON is written in ASCII with escapes, so any console encoding can print
it.

The script changes nothing, installs nothing and opens no network
connection.  It skips version-control folders, virtual environments,
dependency folders, caches and build output.  Only the standard library is
used.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", ".env", "node_modules",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".nox",
    "build", "dist", "site-packages", ".eggs", ".ipynb_checkpoints",
}
CODE_SUFFIXES = {".py", ".ipynb"}
DEPENDENCY_NAMES = {
    "pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "environment.yml",
    "environment.yaml",
}
DEPENDENCY_PATTERN = re.compile(r"^requirements[\w.-]*\.(?:txt|in)$")
CI_PATTERNS = (
    ".github/workflows/*.yml", ".github/workflows/*.yaml", ".gitlab-ci.yml",
    "azure-pipelines.yml", "Jenkinsfile", ".circleci/config.yml", "noxfile.py",
    "tox.ini", "Makefile",
)
MAX_LINE = 160

#: What each category looks for.  The patterns are generic: they find the
#: common call shapes of model clients without naming a vendor.
PATTERNS = {
    "llm_calls": re.compile(
        r"\.(?:chat\.)?completions\.create\(|\.responses\.create\(|\.messages\.create\("
        r"|\.generate_content\(|\bcompletion\(|\blx\.extract\(|\blangextract\b"
        r"|\b(?:llm|model|client|chain|agent)\.(?:invoke|ainvoke|predict|generate|complete"
        r"|chat|run)\("
    ),
    "evidence_fields": re.compile(
        r"""["'](?:quote|quotes|quotation|quotations|evidence|evidence_text|evidence_span"""
        r"""|evidence_quote|citation|citations|supporting_text|supporting_quote|excerpt"""
        r"""|span_text|source_quote|extraction_text|char_interval)["']"""
    ),
    "text_conversion": re.compile(
        r"\b(?:pdfplumber|pypdf|PyPDF2|fitz|pymupdf|pdfminer|BeautifulSoup|html2text"
        r"|markdownify|docx|unstructured|textract|trafilatura|readability)\b"
        r"|\.(?:get_text|extract_text)\("
        r"|\b(?:clean|normali[sz]e|preprocess|chunk|split_text|strip_layout)\w*\("
    ),
    "gtrex_usage": re.compile(r"\bgtrex\b"),
}


def _files(root: Path):
    for directory, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if name not in SKIP_DIRS)
        for name in sorted(names):
            yield Path(directory) / name


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _python_status() -> dict:
    version = sys.version_info
    return {
        "version": "{}.{}.{}".format(*version[:3]),
        "supported_by_gtrex_1_4_9": (3, 10) <= version[:2] <= (3, 14),
    }


def _gtrex_status() -> dict:
    try:
        version = importlib.metadata.version("gtrex")
    except importlib.metadata.PackageNotFoundError:
        return {"installed": False, "version": None}
    return {"installed": True, "version": version}


def _declares_gtrex(path: Path) -> str | None:
    """The line of a dependency file that names gtrex, if any."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if re.search(r"(?<![\w-])gtrex(?![\w-])", line):
            return line.strip()[:MAX_LINE]
    return None


def _notebook_lines(text: str) -> list[tuple[int, int, str]] | None:
    """``(cell, line, text)`` for the lines of a notebook's code cells.

    A notebook is a JSON file.  Its raw lines hold the code with escaped
    quotation marks (``\\"evidence\\"``), next to stored outputs, so the code is
    decoded first.  ``None`` when the text is not a notebook with cells.
    """
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return None
    cells = document.get("cells") if isinstance(document, dict) else None
    if not isinstance(cells, list):
        return None
    found = []
    for cell_number, cell in enumerate(cells, 1):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        source = cell.get("source")
        if isinstance(source, list):
            source = "".join(part for part in source if isinstance(part, str))
        if not isinstance(source, str):
            continue
        for line_number, line in enumerate(source.splitlines(), 1):
            found.append((cell_number, line_number, line))
    return found


def survey(root: Path, max_hits: int) -> dict:
    hits: dict[str, list[dict]] = {name: [] for name in PATTERNS}
    counts = dict.fromkeys(PATTERNS, 0)
    dependency_files = []
    for path in _files(root):
        name = path.name
        if name in DEPENDENCY_NAMES or DEPENDENCY_PATTERN.match(name):
            dependency_files.append({
                "path": _relative(path, root),
                "gtrex_line": _declares_gtrex(path),
            })
        if path.suffix not in CODE_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines = _notebook_lines(text) if path.suffix == ".ipynb" else None
        if lines is None:
            lines = [(None, number, line)
                     for number, line in enumerate(text.splitlines(), 1)]
        for cell, number, line in lines:
            for category, pattern in PATTERNS.items():
                if pattern.search(line):
                    counts[category] += 1
                    if len(hits[category]) < max_hits:
                        hit = {"file": _relative(path, root)}
                        if cell is not None:
                            hit["cell"] = cell
                        hit["line"] = number
                        hit["text"] = line.strip()[:MAX_LINE]
                        hits[category].append(hit)
    ci_files = sorted({
        _relative(path, root) for pattern in CI_PATTERNS for path in root.glob(pattern)
        if path.is_file()
    })
    test_dirs = sorted(
        name for name in ("tests", "test", "testing") if (root / name).is_dir()
    )
    result = {
        "root": str(root),
        "python": _python_status(),
        "gtrex": _gtrex_status(),
        "dependency_files": dependency_files,
        "ci_files": ci_files,
        "test_dirs": test_dirs,
    }
    for category in PATTERNS:
        result[category] = hits[category]
        result[category + "_total"] = counts[category]
    return result


def _count(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("{!r} is not an integer".format(text)) from None
    if value < 1:
        raise argparse.ArgumentTypeError("{} is not a positive integer".format(text))
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="survey.py",
        description="Read-only survey of a repository before gtrex is wired into it. "
        "Prints JSON on standard output.",
    )
    parser.add_argument("root", nargs="?", default=".", help="repository folder (default: .)")
    parser.add_argument(
        "--max-hits", type=_count, default=40, metavar="N",
        help="list at most N lines per category (default 40); totals count all",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        # A message may hold a path the console encoding lacks.
        sys.stderr.reconfigure(errors="backslashreplace")
    except (AttributeError, ValueError):
        pass
    args = build_parser().parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print("survey.py: {}: not a folder".format(root), file=sys.stderr)
        return 2
    result = survey(root, args.max_hits)
    sys.stdout.write(json.dumps(result, ensure_ascii=True, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
