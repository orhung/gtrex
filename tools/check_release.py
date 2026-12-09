"""Hygiene gate for the public tree and the built archives (a repository tool).

    python tools/check_release.py [--tree DIR] [--archives PATH ...]
                                  [--commits RANGE] [--require-terms]

The gate answers one question before a release: does anything that is about
to become public name something that must stay private?  It reads the tree
and the built wheel and sdist, and it reports where it found a problem, never
what it found.

Two kinds of pattern are checked.

*Public patterns* are built in and always on: an absolute path under a user
profile (a drive letter followed by a ``Users`` folder and a name, the same
below a network share, or a POSIX home folder).  Such a path carries an
account name.

*Private terms* come from a file that is not part of this repository.  The
environment variable ``GTREX_HYGIENE_TERMS`` names it: UTF-8, one term per
line, lines that start with ``#`` are comments.  A term matches without
regard to case when the characters on both sides are not ASCII letters or
digits, so a short term inside an ordinary word does not match, and a term
between underscores or in a file name does.  The words of a term may be
joined by blanks, a line break, an underscore, a hyphen or a dot, in the list
and in the text alike, so a name of two words is also found in a file name.
A line break between two words may be followed by the mark that starts a
comment or a quoted line.  When the variable is unset the private pass is
skipped; ``--require-terms`` turns that into a failure, which is what a
release needs.

``--tree`` scans the names and the text of every file that git tracks or
would add (ignored files are left out); without git it walks the folder and
skips ``.git``, caches, virtual environments, ``build`` and ``dist``.  A
tracked file that is missing from the working copy, and a file that cannot
be read, are findings.

``--archives`` takes wheels and sdists (patterns such as ``dist/*`` are
expanded here, so the call is the same in every shell).  Each archive is
scanned member by member, metadata and license file included, together with
the free text of its headers (owner names, comments, and the file name and
comment that gzip stores in an sdist), and its member list must equal the
allow-list pinned below.  With neither option the tree in the
current folder is scanned.

``--commits`` takes a revision or a range as ``git log`` reads it and scans
the author, the committer and the message of each commit, because a push
publishes those too.  The repository is the folder of ``--tree``, or the
current folder.

``--require-terms`` is the form for a release.  Besides the term list it
asks for a working copy that equals the last commit (the gate reads files,
a push publishes commits), and, when archives are given, for exactly one
wheel and one sdist of the same version.  In a git checkout it also reads
every file of the last commit from git itself, so a file that git has been
told to treat as unchanged is read as it was committed.  When git cannot
compare the working copy with the last commit or read that commit, the gate
stops.  An exported tree without ``.git`` is read as it is.

A finding names the file, the line and the position of the term in the list:

    docs/notes.md:12: private term 3 (line 7 of the term list)

The term itself is never printed, also not as part of a file name.  Exit
status 0 when nothing was found, 1 on any finding, 2 when the gate could not
run as asked (no term list under ``--require-terms``, no archive or no file
to read, half of the release pair, uncommitted changes, an unexpected error).

Only the standard library is used.  This file ships in neither the wheel nor
the sdist.
"""

from __future__ import annotations

import argparse
import bisect
import codecs
import glob
import os
import re
import stat
import subprocess
import sys
import tarfile
import unicodedata
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Sequence

TERMS_ENV = "GTREX_HYGIENE_TERMS"

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

_NAME_CHARS = r"[^\\/\s\"'<>|:*?`]+"
# A Windows account name may hold blanks.  They belong to the name when a
# separator follows, so the whole name is hidden when a location is printed.
_NAME = _NAME_CHARS + r"(?:(?: " + _NAME_CHARS + r")+(?=[\\/]))?"
_POSIX_NAME = r"[\w.-]+"
_NOT_IN_A_PATH = r"(?<![A-Za-z0-9._~$-])"

#: Built-in public patterns, always on.  The separators may be doubled, as in
#: JSON or in a Python string.  A placeholder in angle brackets is not a name.
#: Only the folder names ignore case: the boundary in front stays ASCII.
PUBLIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("user-profile path", re.compile(
        r"(?<![A-Za-z0-9])(?i:[A-Za-z]:[\\/]{1,4}Users[\\/]{1,4})" + _NAME)),
    ("user-profile path", re.compile(
        _NOT_IN_A_PATH + r"/(?:mnt/|cygdrive/)?[A-Za-z]/Users/" + _POSIX_NAME)),
    ("user-profile path", re.compile(
        _NOT_IN_A_PATH + r"/(?:var/)?(?:home|Users)/" + _POSIX_NAME)),
    # A network share: a host, a share, then the Users folder and a name.
    ("user-profile path", re.compile(
        r"(?<!\\)\\{2,4}[^\\/\s]+\\{1,4}[^\\/\s]+\\{1,4}(?i:Users)\\{1,4}" + _NAME)),
)

# What separates the words of a term, in the list and in the text.
_WORD_BREAK = r"[\s_.\-]+"
# Between two words in the text: a run of those characters, and after a line
# break the mark that starts a comment or a quoted line.
_BETWEEN = r"(?:[\s_.\-]|(?<=\n)[ \t]*[#>*/;%]+)+"

_KELVIN = chr(0x212A)


def _nfc(text: str) -> str:
    """The composed form (NFC) of ``text``.

    The Kelvin sign is kept as it is: its composed form is the ASCII letter
    K, which would turn a character outside ASCII into a word character.
    """
    if _KELVIN not in text:
        return unicodedata.normalize("NFC", text)
    return _KELVIN.join(unicodedata.normalize("NFC", part) for part in text.split(_KELVIN))


@dataclass(frozen=True, repr=False)
class Term:
    """One private term.  Its text is kept out of ``repr`` and of every message."""

    index: int      # 1-based position among the terms of the list
    line: int       # line of the term in the list file (0 when built in memory)
    pattern: re.Pattern[str]

    def __repr__(self) -> str:
        return "Term(index={})".format(self.index)

    @property
    def label(self) -> str:
        if self.line:
            return "private term {} (line {} of the term list)".format(self.index, self.line)
        return "private term {}".format(self.index)


def _compile(term: str) -> re.Pattern[str]:
    text = _nfc(term)
    # A term made of separators only is kept as it is written.
    parts = [part for part in re.split(_WORD_BREAK, text) if part] or [text]
    body = _BETWEEN.join(re.escape(part) for part in parts)
    # Only the term ignores case.  With the flag on the whole pattern, letters
    # outside ASCII that fold to ASCII ones would count as word characters.
    return re.compile("(?<![A-Za-z0-9])(?i:" + body + ")(?![A-Za-z0-9])")


def make_terms(words: Iterable[str]) -> list[Term]:
    """Terms from strings held in memory (blank entries are dropped)."""
    cleaned = [word.strip() for word in words]
    return [Term(index, 0, _compile(word))
            for index, word in enumerate((w for w in cleaned if w), start=1)]


def load_terms(path: str | Path) -> list[Term]:
    """Read a term list: UTF-8, one term per line, ``#`` starts a comment line."""
    terms: list[Term] = []
    text = Path(path).read_text(encoding="utf-8-sig")
    for number, raw in enumerate(text.splitlines(), start=1):
        term = raw.strip()
        if not term or term.startswith("#"):
            continue
        terms.append(Term(len(terms) + 1, number, _compile(term)))
    return terms


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

@dataclass(frozen=True, order=True)
class Finding:
    """Where a problem is.  ``line`` 0 means the name, not the content."""

    location: str
    line: int
    what: str

    def __str__(self) -> str:
        if self.line:
            return "{}:{}: {}".format(self.location, self.line, self.what)
        return "{}: {}".format(self.location, self.what)


def redact(text: str, terms: Sequence[Term] = ()) -> str:
    """Replace every match in ``text``, so a location can be printed safely."""
    text = _nfc(text)
    spans = [(match.start(), match.end(), "[{}]".format(label))
             for label, pattern in PUBLIC_PATTERNS for match in pattern.finditer(text)]
    spans += [(match.start(), match.end(), "[term {}]".format(term.index))
              for term in terms for match in term.pattern.finditer(text)]
    pieces: list[str] = []
    done = 0
    # Left to right; of two matches that overlap, the earlier and longer one wins.
    for start, end, label in sorted(spans, key=lambda span: (span[0], -span[1])):
        if start < done:
            if end > done:      # the tail of an overlapping match stays hidden too
                done = end
            continue
        pieces.extend((text[done:start], label))
        done = end
    pieces.append(text[done:])
    return "".join(pieces)


def _matches(text: str, terms: Sequence[Term]) -> list[tuple[int, str]]:
    """(offset, label) of every match of a private term or a public pattern.

    ``text`` must be in the composed form, as the terms are (see ``_nfc``).
    """
    found: list[tuple[int, str]] = []
    for term in terms:
        found.extend((match.start(), term.label) for match in term.pattern.finditer(text))
    for label, pattern in PUBLIC_PATTERNS:
        found.extend((match.start(), label) for match in pattern.finditer(text))
    return found


def scan_text(location: str, text: str, terms: Sequence[Term] = ()) -> list[Finding]:
    """Findings in the content of one file, one per line and pattern.

    ``location`` is printed with every match in it replaced.
    """
    text = _nfc(text)
    matches = _matches(text, terms)
    if not matches:
        return []
    starts = [0] + [match.end() for match in re.finditer("\n", text)]
    shown = redact(location, terms)
    return sorted({Finding(shown, bisect.bisect_right(starts, offset), label)
                   for offset, label in matches})


def scan_name(name: str, terms: Sequence[Term] = (), *,
              location: str | None = None) -> list[Finding]:
    """Findings in a file name or an archive member name.

    ``location`` (default: the name) is printed with every match in it replaced.
    """
    return _scan_words(name if location is None else location, [name], terms, "in the name")


def _scan_words(location: str, values: Iterable[str], terms: Sequence[Term],
                where: str) -> list[Finding]:
    """Findings in short strings that have no lines: a name, a header field."""
    labels = {label for value in values for _, label in _matches(_nfc(value), terms)}
    if not labels:
        return []
    shown = redact(location, terms)
    return sorted(Finding(shown, 0, "{} {}".format(label, where)) for label in labels)


_BYTE_ORDER_MARKS = (
    # The 32-bit marks first: the little-endian one begins with the 16-bit one.
    (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
)


def decode(data: bytes) -> str:
    """Text of a file: UTF-8, UTF-16 or UTF-32 with a byte order mark, else byte for byte."""
    for mark, encoding in _BYTE_ORDER_MARKS:
        if data.startswith(mark):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------

_SKIPPED_FOLDERS = frozenset({
    ".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".tox", ".nox",
    "build", "dist", ".venv", "venv",
})


def _git_files(root: Path) -> list[str] | None:
    """Files git tracks or would add under ``root``; None when git cannot say."""
    if not (root / ".git").exists():
        return None
    command = ["git", "-C", str(root), "ls-files", "-z",
               "--cached", "--others", "--exclude-standard"]
    try:
        done = subprocess.run(command, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    names = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    return [name for name in names if name]


def _walked_files(root: Path) -> list[str]:
    names: list[str] = []
    top = True
    for folder, folders, files in os.walk(root):
        # A virtual environment under any name is skipped, but not the folder
        # that was asked for.
        if "pyvenv.cfg" in files and not top:
            folders[:] = []
            continue
        top = False
        folders[:] = sorted(
            name for name in folders
            if name not in _SKIPPED_FOLDERS and not name.endswith(".egg-info")
        )
        for name in files:
            names.append((Path(folder) / name).relative_to(root).as_posix())
    return names


def _tree_listing(root: Path, use_git: bool | None) -> tuple[list[str], list[str]]:
    """(files to read, listed paths that are no file in the working copy)."""
    names = None if use_git is False else _git_files(root)
    if names is None:
        if use_git:
            raise RuntimeError("git cannot list the files")
        names = _walked_files(root)
    present: list[str] = []
    absent: list[str] = []
    for name in sorted(set(names)):
        (present if (root / name).is_file() else absent).append(name)
    return present, absent


def tree_files(root: str | Path, *, use_git: bool | None = None) -> list[str]:
    """Relative POSIX paths of the files a tree scan reads.

    ``use_git`` None asks git when ``root`` is a checkout and walks otherwise;
    False always walks; True fails when git cannot list the files.
    """
    return _tree_listing(Path(root), use_git)[0]


def missing_files(root: str | Path, *, use_git: bool | None = None) -> list[str]:
    """Paths that git lists and that are no file in the working copy.

    A tracked file that was deleted without a commit is one: the last commit
    still holds it, and a tree scan cannot read it.
    """
    return _tree_listing(Path(root), use_git)[1]


def uncommitted_changes(root: str | Path) -> int | None:
    """Number of tracked files that differ from the last commit.

    None when ``root`` is no checkout or git cannot say.  Untracked files do
    not count: the tree scan reads them anyway.
    """
    base = Path(root)
    if not (base / ".git").exists():
        return None
    command = ["git", "--no-optional-locks", "-C", str(base), "status", "--porcelain",
               "--untracked-files=no"]
    try:
        done = subprocess.run(command, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return len([line for line in done.stdout.splitlines() if line.strip()])


def _git_output(root: Path, *arguments: str, given: bytes | None = None) -> bytes:
    command = ["git", "--no-optional-locks", "-C", str(root), *arguments]
    try:
        done = subprocess.run(command, input=given, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise RuntimeError("git cannot run {}".format(arguments[0])) from None
    return done.stdout


def committed_files(root: str | Path) -> list[tuple[str, bytes | None]]:
    """(path, content) of every file in the last commit of the checkout ``root``.

    The content comes from git, not from the working copy.  It is None for an
    entry that is not a file (a submodule).  Raises RuntimeError when git
    cannot list or read the commit.
    """
    base = Path(root)
    listing = _git_output(base, "ls-tree", "-r", "-z", "--full-tree", "HEAD")
    entries: list[tuple[str, str, str]] = []
    for item in listing.split(b"\0"):
        if not item:
            continue
        info, _, name = item.partition(b"\t")
        _, kind, object_id = info.decode("ascii").split(" ")
        entries.append((name.decode("utf-8", "surrogateescape"), kind, object_id))
    blobs = [object_id for _, kind, object_id in entries if kind == "blob"]
    contents: dict[str, bytes] = {}
    if blobs:
        output = _git_output(base, "cat-file", "--batch",
                             given="".join(oid + "\n" for oid in blobs).encode("ascii"))
        position = 0
        for object_id in blobs:
            end = output.find(b"\n", position)
            header = output[position:end].decode("ascii", "replace").split(" ")
            if end < 0 or len(header) != 3 or header[1] != "blob":
                raise RuntimeError("git cannot read a file of the last commit")
            size = int(header[2])
            contents[object_id] = output[end + 1:end + 1 + size]
            position = end + 1 + size + 1
    return [(name, contents[object_id] if kind == "blob" else None)
            for name, kind, object_id in sorted(entries)]


def scan_committed(root: str | Path, terms: Sequence[Term] = ()) -> tuple[int, list[Finding]]:
    """Scan the files of the last commit whose content the working copy does not show.

    A file whose committed bytes equal the bytes in the working copy, apart
    from CRLF against LF line ends, is left out, because :func:`scan_tree`
    reads it.  Returns the number of files read
    and the findings, located as ``<path> (last commit)``.
    """
    base = Path(root)
    findings: list[Finding] = []
    read = 0
    for name, content in committed_files(base):
        if content is None:
            continue
        try:
            # git may write line ends of its own into the working copy.
            if (base / name).read_bytes().replace(b"\r\n", b"\n") == \
                    content.replace(b"\r\n", b"\n"):
                continue
        except OSError:
            pass
        read += 1
        where = name + " (last commit)"
        findings.extend(scan_name(name, terms, location=where))
        findings.extend(scan_text(where, decode(content), terms))
    return read, findings


def scan_tree(root: str | Path, terms: Sequence[Term] = (), *,
              use_git: bool | None = None) -> list[Finding]:
    """Scan the path names and the decoded text of every file of a tree."""
    base = Path(root)
    present, absent = _tree_listing(base, use_git)
    findings: list[Finding] = []
    for name in absent:
        findings.extend(scan_name(name, terms))
        findings.append(Finding(redact(name, terms), 0,
                                "tracked path is not a file in the working copy"))
    for name in present:
        findings.extend(scan_name(name, terms))
        try:
            data = (base / name).read_bytes()
        except OSError as exc:
            # The message of the error holds the path, so only its class is shown.
            findings.append(Finding(redact(name, terms), 0,
                                    "file cannot be read ({})".format(type(exc).__name__)))
            continue
        findings.extend(scan_text(name, decode(data), terms))
    return findings


# ---------------------------------------------------------------------------
# Commits
# ---------------------------------------------------------------------------

_COMMIT_FIELDS = ("author name", "author e-mail", "committer name", "committer e-mail")
_COMMIT_FORMAT = "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B"


def scan_commits(root: str | Path, revisions: str,
                 terms: Sequence[Term] = ()) -> tuple[int, list[Finding]]:
    """Scan the commits that ``git log <revisions>`` lists in the checkout ``root``.

    Returns the number of commits and the findings in their author and
    committer fields and in their messages.  Raises ValueError when git
    cannot list the commits.
    """
    if not revisions.strip() or revisions.lstrip().startswith("-"):
        raise ValueError("not a revision or a range")
    command = ["git", "-C", str(root), "log", "-z", _COMMIT_FORMAT, revisions, "--"]
    try:
        done = subprocess.run(command, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise ValueError("git cannot list the commits") from None
    findings: list[Finding] = []
    count = 0
    for record in done.stdout.decode("utf-8", "replace").split("\0"):
        record = record.strip("\n")
        if not record:
            continue
        commit, *fields, message = record.split("\x1f", 5)
        count += 1
        where = "commit {}".format(commit[:12])
        for field, value in zip(_COMMIT_FIELDS, fields, strict=True):
            findings.extend(_scan_words(where, [value], terms, "in the {}".format(field)))
        findings.extend(Finding(found.location, found.line, found.what + " in the message")
                        for found in scan_text(where, message, terms))
    return count, findings


# ---------------------------------------------------------------------------
# Archives
# ---------------------------------------------------------------------------

_MODULES = (
    "__init__.py", "__main__.py", "align.py", "cli.py", "conformal.py",
    "export_audit.py", "normalize.py", "policy.py", "repair.py", "report.py",
    "verify.py", "py.typed",
)

#: Members of the wheel.  ``{stem}`` is the project name and version, taken
#: from the file name of the archive, for example ``gtrex-1.4.9``.
WHEEL_MEMBERS = frozenset(
    {"gtrex/" + name for name in _MODULES}
    | {"{stem}.dist-info/" + name for name in (
        "METADATA", "WHEEL", "entry_points.txt", "licenses/LICENSE", "RECORD")}
)
WHEEL_OPTIONAL: frozenset[str] = frozenset()

#: Members of the sdist, below its top folder ``{stem}/``.
SDIST_MEMBERS = frozenset(
    {"{stem}/" + name for name in (
        "PKG-INFO", "pyproject.toml", "README.md", "LICENSE", "CHANGELOG.md",
        "examples/quickstart.py")}
    | {"{stem}/src/gtrex/" + name for name in _MODULES}
)
# The build backend copies the ignore file of the repository into the sdist.
SDIST_OPTIONAL = frozenset({"{stem}/.gitignore"})

#: What can go wrong while an archive is read, a truncated or damaged one included.
ARCHIVE_ERRORS = (OSError, EOFError, zlib.error, zipfile.BadZipFile, tarfile.TarError,
                  RuntimeError, NotImplementedError)


@dataclass(frozen=True)
class _Entry:
    """One member of an archive."""

    name: str
    kind: str                   # "file", "folder" or "other" (a link, a device)
    content: bytes | None       # None unless the member is a regular file
    header: tuple[str, ...]     # free text of its header: owner names, comments


def archive_kind(path: str | Path) -> str | None:
    """``wheel``, ``sdist`` or None, from the file name."""
    name = Path(path).name
    if name.endswith(".whl"):
        return "wheel"
    if name.endswith(".tar.gz"):
        return "sdist"
    return None


def _stem(path: Path, kind: str) -> str:
    if kind == "wheel":
        return "-".join(path.name.split("-")[:2])
    return path.name[: -len(".tar.gz")]


def _zip_kind(info: zipfile.ZipInfo) -> str:
    if info.is_dir():
        return "folder"
    # The upper half of the attributes is a POSIX mode when the archive was
    # written on such a system; a link is stored as a member with that mode.
    kind = stat.S_IFMT(info.external_attr >> 16)
    return "file" if kind in (0, stat.S_IFREG) else "other"


def _gzip_header(path: Path) -> tuple[str, ...]:
    """Free text of the gzip header of an sdist: stored file name, comment, extra field."""
    texts: list[str] = []
    with open(path, "rb") as handle:
        fixed = handle.read(10)
        if len(fixed) < 10 or fixed[:2] != b"\x1f\x8b":
            raise tarfile.ReadError("not a gzip file")
        flags = fixed[3]
        if flags & 0x04:
            size = int.from_bytes(handle.read(2), "little")
            extra = handle.read(size)
            if len(extra) < size:
                raise EOFError("the gzip header ends inside its extra field")
            if extra:
                texts.append("gzip extra=" + decode(extra))
        for flag, label in ((0x08, "name"), (0x10, "comment")):
            if not flags & flag:
                continue
            raw = bytearray()
            while True:
                byte = handle.read(1)
                if not byte:
                    raise EOFError("the gzip header ends inside its {} field".format(label))
                if byte == b"\0":
                    break
                raw += byte
            texts.append("gzip {}={}".format(label, decode(bytes(raw))))
    return tuple(texts)


def _entries(path: Path) -> tuple[tuple[str, ...], list[_Entry]]:
    """(free text of the archive header, every member).  Nothing is written to disk."""
    kind = archive_kind(path)
    entries: list[_Entry] = []
    if kind == "wheel":
        with zipfile.ZipFile(path) as bundle:
            top = (decode(bundle.comment),) if bundle.comment else ()
            for info in bundle.infolist():
                sort = _zip_kind(info)
                header = (decode(info.comment),) if info.comment else ()
                content = bundle.read(info) if sort == "file" else None
                entries.append(_Entry(info.filename, sort, content, header))
    elif kind == "sdist":
        with tarfile.open(path, "r:gz") as bundle:
            for member in bundle:
                sort = "folder" if member.isdir() else "file" if member.isfile() else "other"
                header = tuple(
                    [text for text in (member.uname, member.gname, member.linkname) if text]
                    + ["{}={}".format(key, value)
                       for key, value in sorted(member.pax_headers.items())]
                )
                handle = bundle.extractfile(member) if sort == "file" else None
                content = None if handle is None else handle.read()
                entries.append(_Entry(member.name, sort, content, header))
            top = _gzip_header(path) + tuple(
                "{}={}".format(key, value) for key, value in sorted(bundle.pax_headers.items()))
    else:
        raise ValueError("not a wheel (.whl) or an sdist (.tar.gz)")
    return top, entries


def read_archive(path: str | Path) -> list[tuple[str, bytes | None]]:
    """(member name, content) for every member that is not a folder.

    The content is None for a member that is not a regular file (a link, a
    device).  Nothing is written to disk.
    """
    return [(entry.name, entry.content)
            for entry in _entries(Path(path))[1] if entry.kind != "folder"]


def scan_archive(path: str | Path, terms: Sequence[Term] = ()) -> list[Finding]:
    """Scan a wheel or an sdist: member names, folders included, header text, content."""
    archive = Path(path)
    top, entries = _entries(archive)
    here = archive.as_posix()
    findings = scan_name(archive.name, terms, location=here)
    findings.extend(_scan_words(here, top, terms, "in the archive header"))
    for entry in entries:
        where = here + "!" + entry.name
        findings.extend(scan_name(entry.name, terms, location=where))
        findings.extend(_scan_words(where, entry.header, terms, "in the archive header"))
        if entry.content is not None:
            findings.extend(scan_text(where, decode(entry.content), terms))
    return findings


def check_members(path: str | Path, terms: Sequence[Term] = ()) -> list[Finding]:
    """Compare the member list of an archive with the pinned allow-list.

    A folder entry is allowed when a member of the allow-list lies below it.
    ``terms`` only serves to keep a private term out of a printed member name.
    """
    archive = Path(path)
    kind = archive_kind(archive)
    if kind is None:
        raise ValueError("not a wheel (.whl) or an sdist (.tar.gz)")
    stem = _stem(archive, kind)
    wanted, optional = ((WHEEL_MEMBERS, WHEEL_OPTIONAL) if kind == "wheel"
                        else (SDIST_MEMBERS, SDIST_OPTIONAL))
    required = {name.format(stem=stem) for name in wanted}
    allowed = required | {name.format(stem=stem) for name in optional}
    folders = {parent.as_posix() for name in allowed
               for parent in PurePosixPath(name).parents if parent.name}
    entries = _entries(archive)[1]
    present = Counter(entry.name for entry in entries if entry.kind != "folder")
    irregular = {entry.name for entry in entries if entry.kind == "other"}
    problems: set[tuple[str, str]] = set()
    for entry in entries:
        if entry.kind == "folder" and entry.name.rstrip("/") not in folders:
            problems.add((entry.name, "folder is not on the {} allow-list".format(kind)))
    for name, count in present.items():
        if name not in allowed:
            problems.add((name, "member is not on the {} allow-list".format(kind)))
        elif name in irregular:
            problems.add((name, "member is not a regular file"))
        elif count > 1:
            problems.add((name, "member appears {} times".format(count)))
    for name in required - set(present):
        problems.add((name, "required {} member is missing".format(kind)))
    return sorted(Finding(redact(archive.as_posix() + "!" + name, terms), 0, what)
                  for name, what in problems)


def release_pair(archives: Sequence[str]) -> tuple[int, int, bool]:
    """(wheels, sdists, whether they are one wheel and one sdist of one version)."""
    stems = set()
    kinds: Counter[str] = Counter()
    for archive in archives:
        kind = archive_kind(archive)
        if kind is not None:
            kinds[kind] += 1
            stems.add(_stem(Path(archive), kind))
    whole = kinds["wheel"] == 1 and kinds["sdist"] == 1 and len(stems) == 1
    return kinds["wheel"], kinds["sdist"], whole


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def _say(text: str, *, error: bool = False) -> None:
    # Escaped ASCII, so a console code page can never make the gate crash.
    stream = sys.stderr if error else sys.stdout
    stream.write(text.encode("ascii", "backslashreplace").decode("ascii") + "\n")


def _stop(text: str) -> int:
    _say("check_release: " + text, error=True)
    return 2


def _error_name(exc: BaseException) -> str:
    kind = type(exc)
    return kind.__name__ if kind.__name__ != "error" else "{}.error".format(kind.__module__)


def _expand(patterns: Sequence[str]) -> tuple[list[str], list[str]]:
    """Archive paths for the given paths and patterns, and what matched nothing."""
    paths: list[str] = []
    unmatched: list[str] = []
    for pattern in patterns:
        hits = sorted(hit for hit in glob.glob(pattern) if os.path.isfile(hit))
        if not hits and os.path.isfile(pattern):
            hits = [pattern]
        if not hits:
            unmatched.append(pattern)
        paths.extend(hit for hit in hits if hit not in paths)
    return paths, unmatched


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_release.py",
        description="Hygiene gate for the public tree and the built archives.",
    )
    parser.add_argument("--tree", metavar="DIR",
                        help="scan this tree (the default when nothing else is given: .)")
    parser.add_argument("--archives", metavar="PATH", nargs="+",
                        help="wheels and sdists to scan; patterns such as dist/* are expanded")
    parser.add_argument("--commits", metavar="RANGE",
                        help="scan the author, committer and message of these commits "
                             "(a revision or a range as git log reads it)")
    parser.add_argument("--require-terms", action="store_true",
                        help="the form for a release: fail when {} names no term list, when "
                             "the working copy differs from the last commit, or when the "
                             "archives are not one wheel and one sdist".format(TERMS_ENV))
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except Exception as exc:
        # A traceback would print the message of the error, and with it a path
        # that may hold a private term.  Only the class of the error is shown.
        return _stop("stopped by an unexpected error ({})".format(_error_name(exc)))


def _run(args: argparse.Namespace) -> int:
    terms: list[Term] = []
    source = os.environ.get(TERMS_ENV, "").strip()
    if source:
        try:
            terms = load_terms(source)
        except (OSError, UnicodeDecodeError) as exc:
            return _stop("the term list named by {} cannot be read ({})".format(
                TERMS_ENV, type(exc).__name__))
        if not terms:
            return _stop("the term list named by {} holds no term".format(TERMS_ENV))
    elif args.require_terms:
        return _stop("--require-terms needs {} to name the private term list".format(TERMS_ENV))

    alone = args.tree is None and not args.archives and not args.commits
    tree = "." if alone else args.tree
    archives, unmatched = _expand(args.archives or [])
    if unmatched:
        for pattern in unmatched:
            _say("check_release: no archive at {}".format(redact(pattern, terms)), error=True)
        return 2
    if args.require_terms and args.archives:
        wheels, sdists, whole = release_pair(archives)
        if not whole:
            return _stop("--require-terms needs one wheel and one sdist of the same version; "
                         "--archives gave {} wheel(s) and {} sdist(s)".format(wheels, sdists))

    findings: list[Finding] = []
    scanned = 0
    commits = 0
    if tree is not None:
        shown = redact(Path(tree).as_posix(), terms)
        if not Path(tree).is_dir():
            return _stop("no folder at {}".format(shown))
        names = tree_files(tree)
        if not names and not missing_files(tree):
            return _stop("no file to read under {}".format(shown))
        if args.require_terms:
            changed = uncommitted_changes(tree)
            if changed is None and (Path(tree) / ".git").exists():
                return _stop("git cannot compare the working copy under {} with the last "
                             "commit".format(shown))
            if changed:
                return _stop("{} tracked file(s) under {} differ from the last commit; "
                             "--require-terms checks what is committed, so commit "
                             "first".format(changed, shown))
        scanned += len(names)
    if args.commits:
        try:
            commits, found = scan_commits(args.tree or ".", args.commits, terms)
        except ValueError:
            return _stop("git cannot list the commits {}".format(redact(args.commits, terms)))
        if not commits:
            return _stop("no commit in {}".format(redact(args.commits, terms)))
        findings.extend(found)
    if tree is not None:
        findings.extend(scan_tree(tree, terms))
        if args.require_terms and (Path(tree) / ".git").exists():
            try:
                read, found = scan_committed(tree, terms)
            except RuntimeError:
                return _stop("git cannot read the last commit under {}".format(
                    redact(Path(tree).as_posix(), terms)))
            scanned += read
            findings.extend(found)
    for archive in archives:
        if archive_kind(archive) is None:
            findings.append(Finding(redact(Path(archive).as_posix(), terms), 0,
                                    "not a wheel (.whl) or an sdist (.tar.gz)"))
            continue
        try:
            members = len(read_archive(archive))
            found = scan_archive(archive, terms) + check_members(archive, terms)
        except ARCHIVE_ERRORS as exc:
            findings.append(Finding(redact(Path(archive).as_posix(), terms), 0,
                                    "archive cannot be read ({})".format(_error_name(exc))))
            continue
        scanned += members
        findings.extend(found)

    for finding in findings:
        _say(str(finding))
    _say("check_release: {} finding(s); {} file(s) read{}{}{}; private terms: {}".format(
        len(findings), scanned,
        "" if tree is None else ", tree {}".format(redact(Path(tree).as_posix(), terms)),
        ", {} archive(s)".format(len(archives)) if archives else "",
        ", {} commit(s)".format(commits) if args.commits else "",
        "{} loaded".format(len(terms)) if terms else "pass skipped ({} is unset)".format(
            TERMS_ENV),
    ))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
