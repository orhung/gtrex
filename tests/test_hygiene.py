"""The release hygiene gate (tools/check_release.py).

Detection is proved with invented stand-in terms.  The real term list is not
part of this repository: the environment variable GTREX_HYGIENE_TERMS names
it, and the one test that needs it is skipped when the variable is unset.
"""

import ast
import codecs
import gzip
import hashlib
import importlib.util
import io
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "check_release.py"

_spec = importlib.util.spec_from_file_location("check_release", TOOL)
check_release = importlib.util.module_from_spec(_spec)
sys.modules["check_release"] = check_release
_spec.loader.exec_module(check_release)

Finding = check_release.Finding

# Invented stand-ins: a short one that hides inside ordinary words, and a name
# of two words.
SHORT = "UMBR"
NAME = "Velmora Ridge"
TERMS = check_release.make_terms([SHORT, NAME])

STEM = "gtrex-9.9.9"
MODULES = (
    "__init__.py", "__main__.py", "align.py", "cli.py", "conformal.py",
    "export_audit.py", "normalize.py", "policy.py", "repair.py", "report.py",
    "verify.py",
)


def wheel_members(stem=STEM):
    members = {"gtrex/" + name: "# module\n" for name in MODULES}
    members["gtrex/py.typed"] = ""
    info = stem + ".dist-info/"
    members[info + "METADATA"] = "Metadata-Version: 2.4\nName: gtrex\nVersion: 9.9.9\n"
    members[info + "WHEEL"] = "Wheel-Version: 1.0\n"
    members[info + "entry_points.txt"] = "[console_scripts]\ngtrex = gtrex.cli:main\n"
    members[info + "licenses/LICENSE"] = "An invented license text.\n"
    members[info + "RECORD"] = "gtrex/__init__.py,,\n"
    return members


def sdist_members(stem=STEM):
    top = stem + "/"
    members = {top + "src/gtrex/" + name: "# module\n" for name in MODULES}
    members[top + "src/gtrex/py.typed"] = ""
    members[top + "PKG-INFO"] = "Metadata-Version: 2.4\nName: gtrex\nVersion: 9.9.9\n"
    members[top + "pyproject.toml"] = "[project]\nname = 'gtrex'\n"
    members[top + "README.md"] = "# gtrex\n"
    members[top + "LICENSE"] = "An invented license text.\n"
    members[top + "CHANGELOG.md"] = "# Changelog\n"
    members[top + "examples/quickstart.py"] = "print('quickstart')\n"
    return members


def write_wheel(folder, members, name=STEM + "-py3-none-any.whl"):
    path = folder / name
    with zipfile.ZipFile(path, "w") as bundle:
        for member, text in members.items():
            bundle.writestr(member, text)
    return path


def write_sdist(folder, members, name=STEM + ".tar.gz", links=(), folders=()):
    path = folder / name
    with tarfile.open(path, "w:gz") as bundle:
        for member in folders:
            info = tarfile.TarInfo(member)
            info.type = tarfile.DIRTYPE
            bundle.addfile(info)
        for member, text in members.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(member)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
        for member in links:
            info = tarfile.TarInfo(member)
            info.type = tarfile.SYMTYPE
            info.linkname = "elsewhere"
            bundle.addfile(info)
    return path


def profile_paths():
    """User-profile paths, built here so that this file holds no such literal."""
    account = "someone"
    drive = "C" + ":"
    return {
        "windows": "\\".join([drive, "Users", account, "notes.txt"]),
        "windows forward": "/".join([drive, "Users", account, "notes.txt"]),
        "windows doubled": "\\\\".join([drive, "Users", account, "notes.txt"]),
        "posix home": "/".join(["", "home", account, "notes.txt"]),
        "posix users": "/".join(["", "Users", account, "notes.txt"]),
        "drive as a folder": "/".join(["", "c", "Users", account, "notes.txt"]),
        "mounted drive": "/".join(["", "mnt", "c", "Users", account, "notes.txt"]),
    }


def more_profile_paths():
    """(path, the words of the account name) for further forms, also built here."""
    drive = "C" + ":"
    back = "\\"
    share = ["host", "share", "Users", "someone", "notes.txt"]
    return {
        "cygwin drive": ("/".join(["", "cygdrive", "c", "Users", "someone", "notes.txt"]),
                         ["someone"]),
        "network share": (back * 2 + back.join(share), ["someone"]),
        "network share doubled": (back * 4 + (back * 2).join(share), ["someone"]),
        "administrative share": (
            back * 2 + back.join(["host", "C$", "Users", "someone", "notes.txt"]), ["someone"]),
        "posix var home": ("/".join(["", "var", "home", "someone", "notes.txt"]), ["someone"]),
        "posix accented name": ("/".join(["", "home", "\u00e9toile", "notes.txt"]),
                                ["\u00e9toile", "toile"]),
        "posix cjk name": ("/".join(["", "home", "\u5c71\u7530", "notes.txt"]),
                           ["\u5c71", "\u7530"]),
        "windows name with a blank": (back.join([drive, "Users", "avery quill", "notes.txt"]),
                                      ["avery", "quill"]),
    }


def git_repository(folder):
    """A new repository in ``folder``; returns a function that runs git in it.

    The test is skipped when git is missing or cannot work here.
    """
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")

    def run(*arguments, email="tester@example.org"):
        command = [git, "-C", str(folder), "-c", "user.name=A Tester",
                   "-c", "user.email=" + email, "-c", "commit.gpgsign=false", *arguments]
        try:
            done = subprocess.run(command, check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            pytest.skip("git cannot run {} here".format(arguments[0]))
        return done.stdout.decode("utf-8").strip()

    run("init", "-q")
    return run


def shown(findings):
    return "\n".join(str(finding) for finding in findings)


# ---------------------------------------------------------------------------
# Term lists and matching
# ---------------------------------------------------------------------------

def test_term_list_is_utf8_one_term_per_line_with_comment_lines(tmp_path):
    listing = tmp_path / "terms.txt"
    listing.write_bytes(
        "\ufeff# a comment\n\n{}\n   # an indented comment\n  {}  \nS\u00e9rac\n".format(
            SHORT, NAME).encode("utf-8"))
    terms = check_release.load_terms(listing)
    assert [(term.index, term.line) for term in terms] == [(1, 3), (2, 5), (3, 6)]
    assert terms[2].pattern.search("the s\u00c9rac file")
    # A decomposed letter in the text is the same letter.
    assert check_release.scan_text("f", "x\nthe Se\u0301rac file", terms) == [
        Finding("f", 2, "private term 3 (line 6 of the term list)")]
    assert check_release.scan_name("se\u0301rac.txt", terms) == [
        Finding("[term 3].txt", 0, "private term 3 (line 6 of the term list) in the name")]
    assert check_release.load_terms(str(listing))[1].label == \
        "private term 2 (line 5 of the term list)"


def test_term_text_stays_out_of_repr_and_label():
    for term in TERMS:
        for text in (repr(term), str(term), term.label):
            assert SHORT.lower() not in text.lower()
            assert "velmora" not in text.lower()


def test_term_in_the_text_of_a_file_is_found_with_file_line_and_index(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "notes.md").write_text(
        "first line\nthe umbr run\nnothing here\nUMBR again, and (Umbr) once more\n",
        encoding="utf-8")
    assert check_release.scan_tree(tmp_path, TERMS, use_git=False) == [
        Finding("docs/notes.md", 2, "private term 1"),
        Finding("docs/notes.md", 4, "private term 1"),
    ]


@pytest.mark.parametrize("text", [
    "umbr_", "_umbr", "an_umbr_file", "umbr.", "(umbr)", "umbr-2", "umbr", "\u00e9umbr",
])
def test_term_matches_between_characters_that_are_not_ascii_letters_or_digits(text):
    assert check_release.scan_text("f", text, TERMS) == [Finding("f", 1, "private term 1")]


@pytest.mark.parametrize("text", [
    "umbrella", "penumbra", "Penumbral shadows", "umbr2", "2umbr", "xumbr", "UMBRS",
    "velmoraridge", "Velmora Ridgeway", "Velmora, Ridge",
])
def test_ordinary_word_that_contains_the_term_is_not_reported(text):
    assert check_release.scan_text("f", text, TERMS) == []


def test_term_of_two_words_is_found_across_a_line_break_and_extra_blanks():
    text = "intro\nthe velmora\n   ridge sample\nand Velmora\tRidge again\n"
    assert check_release.scan_text("f", text, TERMS) == [
        Finding("f", 2, "private term 2"),
        Finding("f", 4, "private term 2"),
    ]


@pytest.mark.parametrize("text", [
    "velmora_ridge.txt", "Velmora-Ridge", "velmora.ridge", "notes_velmora_ridge_v2.txt",
    "VELMORA__RIDGE", "velmora - ridge",
])
def test_term_of_two_words_is_found_when_a_separator_joins_them(text):
    assert check_release.scan_text("f", text, TERMS) == [Finding("f", 1, "private term 2")]
    named = check_release.scan_name(text, TERMS)
    assert [finding.what for finding in named] == ["private term 2 in the name"]
    assert "velmora" not in shown(named).lower() and "ridge" not in shown(named).lower()


def test_term_written_with_a_separator_matches_the_other_spellings():
    terms = check_release.make_terms(["Velmora-Ridge", "ost.mark"])
    for text in ("velmora ridge", "velmora_ridge", "Velmora-Ridge", "velmora\nridge"):
        assert check_release.scan_text("f", text, terms) == [Finding("f", 1, "private term 1")]
    for text in ("ost.mark", "ost mark", "OST_MARK"):
        assert check_release.scan_text("f", text, terms) == [Finding("f", 1, "private term 2")]
    for text in ("velmoraridge", "ostmark", "post.mark", "ost.marks", "ost, mark"):
        assert check_release.scan_text("f", text, terms) == [], text
    # A term made of separators only is kept as it is written.
    dashes = check_release.make_terms(["--"])
    assert check_release.scan_text("f", "a -- b", dashes) == [Finding("f", 1, "private term 1")]
    assert check_release.scan_text("f", "a - b", dashes) == []


@pytest.mark.parametrize("text", [
    "# the velmora\n# ridge sample", "> velmora\n> ridge", " * velmora\n * ridge",
    "// velmora\n//ridge", "    ; velmora\n    ; ridge", "% velmora\r\n% ridge",
])
def test_term_of_two_words_is_found_across_wrapped_comment_or_quoted_lines(text):
    assert check_release.scan_text("f", text, TERMS) == [Finding("f", 1, "private term 2")]


def test_comment_mark_between_two_words_on_one_line_is_not_a_separator():
    for text in ("velmora # ridge", "velmora > ridge", "velmora / ridge"):
        assert check_release.scan_text("f", text, TERMS) == [], text


@pytest.mark.parametrize("neighbour", [
    "\u0130", "\u0131", "\u017f", "\u212a", "\u00e9", "\u00df",
])
def test_letter_outside_ascii_next_to_a_term_is_a_boundary_whatever_it_folds_to(neighbour):
    # Dotted I, dotless i, long s and the Kelvin sign fold or compose to ASCII
    # letters; they are still not ASCII letters.
    for text in (neighbour + "umbr", "umbr" + neighbour, neighbour + "UMBR" + neighbour):
        assert check_release.scan_text("f", text, TERMS) == [
            Finding("f", 1, "private term 1")], ascii(text)
    assert check_release.scan_name(neighbour + "umbr.txt", TERMS) == [
        Finding(neighbour + "[term 1].txt", 0, "private term 1 in the name")]


def test_term_in_a_file_name_between_underscores_is_found_and_not_printed(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "notes_umbr_draft.txt").write_text("plain text\n", encoding="utf-8")
    (tmp_path / "data" / "umbrella.txt").write_text("plain text\n", encoding="utf-8")
    findings = check_release.scan_tree(tmp_path, TERMS, use_git=False)
    assert findings == [
        Finding("data/notes_[term 1]_draft.txt", 0, "private term 1 in the name"),
    ]
    assert SHORT.lower() not in shown(findings).lower()


def test_term_in_a_folder_name_is_hidden_in_every_location_below_it(tmp_path):
    folder = tmp_path / "umbr"
    folder.mkdir()
    (folder / "a.txt").write_text("velmora ridge\n", encoding="utf-8")
    findings = check_release.scan_tree(tmp_path, TERMS, use_git=False)
    assert findings == [
        Finding("[term 1]/a.txt", 0, "private term 1 in the name"),
        Finding("[term 1]/a.txt", 1, "private term 2"),
    ]


def test_text_that_is_not_utf8_is_still_read(tmp_path):
    (tmp_path / "latin.txt").write_bytes(b"caf\xe9 \xff umbr\n")
    (tmp_path / "wide.txt").write_bytes("\ufeffline\nvelmora ridge\n".encode("utf-16-le"))
    assert check_release.scan_tree(tmp_path, TERMS, use_git=False) == [
        Finding("latin.txt", 1, "private term 1"),
        Finding("wide.txt", 2, "private term 2"),
    ]


def test_utf32_text_with_a_byte_order_mark_is_read(tmp_path):
    text = "line\nvelmora ridge\n"
    (tmp_path / "be.txt").write_bytes(codecs.BOM_UTF32_BE + text.encode("utf-32-be"))
    (tmp_path / "le.txt").write_bytes(codecs.BOM_UTF32_LE + text.encode("utf-32-le"))
    assert check_release.scan_tree(tmp_path, TERMS, use_git=False) == [
        Finding("be.txt", 2, "private term 2"),
        Finding("le.txt", 2, "private term 2"),
    ]
    # Sixteen-bit text whose mark is followed by other characters is unchanged.
    assert check_release.decode(codecs.BOM_UTF16_LE + "umbr".encode("utf-16-le")) == "umbr"


# ---------------------------------------------------------------------------
# Public patterns
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", sorted(profile_paths()))
def test_user_profile_path_is_reported_without_a_term_list(tmp_path, kind):
    path = profile_paths()[kind]
    (tmp_path / "log.txt").write_text("ok\nsaved to {} today\n".format(path), encoding="utf-8")
    findings = check_release.scan_tree(tmp_path, use_git=False)
    assert findings == [Finding("log.txt", 2, "user-profile path")]
    assert "someone" not in check_release.redact("saved to {} today".format(path))


@pytest.mark.parametrize("kind", sorted(more_profile_paths()))
def test_further_forms_of_a_user_profile_path_are_reported_and_hidden(kind):
    path, words = more_profile_paths()[kind]
    text = "ok\nsaved to {} today\n".format(path)
    assert check_release.scan_text("f", text) == [Finding("f", 2, "user-profile path")]
    hidden = check_release.redact("saved to {} today".format(path))
    assert hidden.endswith("notes.txt today")
    for word in words:
        assert word not in hidden, ascii(hidden)


def test_words_after_a_user_profile_path_are_not_taken_for_the_account_name():
    folder = profile_paths()["windows"].rsplit("\\", 1)[0]
    assert check_release.redact("the folder {} was used here".format(folder)) == \
        "the folder [user-profile path] was used here"


def test_placeholders_and_urls_are_not_user_profile_paths():
    drive = "C" + ":"
    harmless = [
        "\\".join([drive, "Users", "<name>", "notes.txt"]),
        "/".join(["", "home", "<name>", "notes.txt"]),
        "https://example.org" + "/".join(["", "home", "page"]),
        "https://example.org" + "/".join(["", "a", "Users", "page"]),
        "site" + "/".join(["", "Users", "guide"]),
        "\\".join([drive, "Program Files", "tool"]),
        "the ratio users" + "/" + "home is 3",
        "/".join(["", "home", "$USER", "notes.txt"]),
        "/".join(["", "home", "{user}", "notes.txt"]),
        "/".join(["", "home", "%s", "notes.txt"]),
        "\\".join(["", "", "host", "share", "docs", "notes.txt"]),
    ]
    for text in harmless:
        assert check_release.scan_text("f", text) == [], text


def test_this_file_holds_no_user_profile_literal():
    assert check_release.scan_text("f", Path(__file__).read_text(encoding="utf-8")) == []


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------

def test_walk_skips_git_folder_caches_build_and_dist(tmp_path):
    for folder in (".git", "__pycache__", ".pytest_cache", ".ruff_cache", "build", "dist",
                   "pkg.egg-info", "src/__pycache__", "src", "env", "env/lib"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / "x.txt").write_text("umbr\n", encoding="utf-8")
    (tmp_path / "env" / "pyvenv.cfg").write_text("home = elsewhere\n", encoding="utf-8")
    assert check_release.tree_files(tmp_path, use_git=False) == ["src/x.txt"]
    assert check_release.scan_tree(tmp_path, TERMS, use_git=False) == [
        Finding("src/x.txt", 1, "private term 1"),
    ]


def test_git_checkout_is_scanned_through_git_and_ignored_files_are_left_out(tmp_path):
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    try:
        subprocess.run([git, "init", "-q", str(tmp_path)], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git cannot create a repository here")
    (tmp_path / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    for folder in ("tracked", "untracked", "ignored"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "x.txt").write_text("umbr\n", encoding="utf-8")
    subprocess.run([git, "-C", str(tmp_path), "add", ".gitignore", "tracked"],
                   check=True, capture_output=True)
    assert check_release.tree_files(tmp_path) == [
        ".gitignore", "tracked/x.txt", "untracked/x.txt"]
    assert check_release.tree_files(tmp_path, use_git=True) == check_release.tree_files(tmp_path)
    assert check_release.scan_tree(tmp_path, TERMS) == [
        Finding("tracked/x.txt", 1, "private term 1"),
        Finding("untracked/x.txt", 1, "private term 1"),
    ]


def test_folder_that_is_asked_for_is_read_even_when_it_is_a_virtual_environment(tmp_path):
    (tmp_path / "pyvenv.cfg").write_text("home = elsewhere\n", encoding="utf-8")
    (tmp_path / "a.txt").write_text("umbr\n", encoding="utf-8")
    (tmp_path / "env").mkdir()
    (tmp_path / "env" / "pyvenv.cfg").write_text("home = elsewhere\n", encoding="utf-8")
    (tmp_path / "env" / "b.txt").write_text("umbr\n", encoding="utf-8")
    assert check_release.tree_files(tmp_path, use_git=False) == ["a.txt", "pyvenv.cfg"]


def test_file_that_cannot_be_read_is_a_finding_and_its_name_stays_hidden(
        tmp_path, term_list, monkeypatch, capsys):
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "umbr_notes.txt").write_text("plain\n", encoding="utf-8")
    (tree / "other.txt").write_text("velmora ridge\n", encoding="utf-8")
    read_bytes = Path.read_bytes

    def locked(self):
        if self.name == "umbr_notes.txt":
            raise PermissionError(13, "Permission denied", str(self))
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", locked)
    assert sorted(check_release.scan_tree(tree, TERMS, use_git=False)) == sorted([
        Finding("other.txt", 1, "private term 2"),
        Finding("[term 1]_notes.txt", 0, "private term 1 in the name"),
        Finding("[term 1]_notes.txt", 0, "file cannot be read (PermissionError)"),
    ])
    assert check_release.main(["--tree", str(tree), "--require-terms"]) == 1
    out, err = capsys.readouterr()
    assert "[term 1]_notes.txt: file cannot be read (PermissionError)" in out.splitlines()
    assert "other.txt:1: private term 2 (line 4 of the term list)" in out.splitlines()
    printed = (out + err).lower()
    assert "umbr" not in printed and "velmora" not in printed and "traceback" not in printed


def test_tracked_file_missing_from_the_working_copy_is_a_finding(tmp_path):
    run = git_repository(tmp_path)
    (tmp_path / "kept.txt").write_text("fine\n", encoding="utf-8")
    (tmp_path / "notes_umbr.txt").write_text("the umbr run\n", encoding="utf-8")
    run("add", ".")
    (tmp_path / "notes_umbr.txt").unlink()
    assert check_release.tree_files(tmp_path) == ["kept.txt"]
    assert check_release.missing_files(tmp_path) == ["notes_umbr.txt"]
    assert sorted(check_release.scan_tree(tmp_path, TERMS)) == sorted([
        Finding("notes_[term 1].txt", 0, "private term 1 in the name"),
        Finding("notes_[term 1].txt", 0, "tracked path is not a file in the working copy"),
    ])


def test_asking_for_git_outside_a_checkout_is_an_error(tmp_path):
    with pytest.raises(RuntimeError):
        check_release.tree_files(tmp_path, use_git=True)


def test_repository_tree_passes_the_public_patterns():
    findings = check_release.scan_tree(ROOT)
    assert findings == [], shown(findings)


def test_repository_tree_passes_the_private_term_list():
    source = os.environ.get(check_release.TERMS_ENV, "").strip()
    if not source:
        pytest.skip("{} is unset".format(check_release.TERMS_ENV))
    terms = check_release.load_terms(source)
    assert terms, "the term list holds no term"
    findings = check_release.scan_tree(ROOT, terms)
    assert findings == [], shown(findings)


# ---------------------------------------------------------------------------
# Archives
# ---------------------------------------------------------------------------

def test_term_in_wheel_metadata_record_license_and_member_name_is_found(tmp_path):
    members = wheel_members()
    info = STEM + ".dist-info/"
    members[info + "METADATA"] += "Summary: checked\n\nBuilt for the umbr study.\n"
    members[info + "RECORD"] += "gtrex/velmora ridge.txt,,\n"
    members[info + "licenses/LICENSE"] += "Copyright Velmora\nRidge.\n"
    members["gtrex/umbr_notes.py"] = "# nothing\n"
    path = write_wheel(tmp_path, members)
    where = path.as_posix() + "!"
    findings = check_release.scan_archive(path, TERMS)
    assert sorted(findings) == sorted([
        Finding(check_release.redact(where) + info + "METADATA", 6, "private term 1"),
        Finding(check_release.redact(where) + info + "RECORD", 2, "private term 2"),
        Finding(check_release.redact(where) + info + "licenses/LICENSE", 2, "private term 2"),
        Finding(check_release.redact(where) + "gtrex/[term 1]_notes.py", 0,
                "private term 1 in the name"),
    ])
    assert SHORT.lower() not in shown(findings).lower()


def test_term_in_sdist_pkg_info_and_member_name_is_found(tmp_path):
    members = sdist_members()
    members[STEM + "/PKG-INFO"] += "Author: the UMBR group\n"
    members[STEM + "/src/gtrex/data_umbr.json"] = "{}\n"
    path = write_sdist(tmp_path, members)
    where = check_release.redact(path.as_posix() + "!" + STEM + "/")
    assert sorted(check_release.scan_archive(path, TERMS)) == sorted([
        Finding(where + "PKG-INFO", 4, "private term 1"),
        Finding(where + "src/gtrex/data_[term 1].json", 0, "private term 1 in the name"),
    ])


def test_term_in_the_file_name_of_an_archive_is_found(tmp_path):
    path = write_sdist(tmp_path, sdist_members("gtrex_umbr-9.9.9"), name="gtrex_umbr-9.9.9.tar.gz")
    findings = check_release.scan_archive(path, TERMS)
    assert any(f.line == 0 and f.what == "private term 1 in the name"
               and f.location.endswith("gtrex_[term 1]-9.9.9.tar.gz") for f in findings)
    assert SHORT.lower() not in shown(findings).lower()


def test_user_profile_path_inside_an_archive_is_reported(tmp_path):
    members = wheel_members()
    members[STEM + ".dist-info/RECORD"] += profile_paths()["windows"] + ",,\n"
    path = write_wheel(tmp_path, members)
    findings = check_release.scan_archive(path)
    assert [(f.line, f.what) for f in findings] == [(2, "user-profile path")]


def test_clean_synthetic_archives_pass(tmp_path):
    wheel = write_wheel(tmp_path, wheel_members())
    sdist = write_sdist(tmp_path, sdist_members())
    for path in (wheel, sdist):
        assert check_release.scan_archive(path, TERMS) == []
        assert check_release.check_members(path) == []


def test_allow_lists_are_the_pinned_member_lists():
    assert {name.format(stem=STEM) for name in check_release.WHEEL_MEMBERS} == set(wheel_members())
    assert {name.format(stem=STEM) for name in check_release.SDIST_MEMBERS} == set(sdist_members())
    assert check_release.WHEEL_OPTIONAL == frozenset()
    assert check_release.SDIST_OPTIONAL == {"{stem}/.gitignore"}
    assert len(MODULES) == 11 and "__main__.py" in MODULES


def test_the_ignore_file_is_allowed_in_the_sdist_and_not_required(tmp_path):
    members = sdist_members()
    members[STEM + "/.gitignore"] = "dist/\n"
    assert check_release.check_members(write_sdist(tmp_path, members)) == []
    assert check_release.check_members(write_sdist(tmp_path, sdist_members())) == []


def test_a_module_that_is_not_part_of_the_release_fails_both_archives(tmp_path):
    members = wheel_members()
    members["gtrex/extra_module.py"] = "# a module left over in a working copy\n"
    path = write_wheel(tmp_path, members)
    assert [(f.location.rpartition("!")[2], f.what) for f in check_release.check_members(path)] \
        == [("gtrex/extra_module.py", "member is not on the wheel allow-list")]
    members = sdist_members()
    members[STEM + "/src/gtrex/extra_module.py"] = "# a module left over in a working copy\n"
    path = write_sdist(tmp_path, members)
    assert [(f.location.rpartition("!")[2], f.what) for f in check_release.check_members(path)] \
        == [(STEM + "/src/gtrex/extra_module.py", "member is not on the sdist allow-list")]


@pytest.mark.parametrize("extra", [
    "gtrex/notes.txt", "gtrex/data/sample.jsonl", "tests/test_x.py",
    STEM + ".dist-info/licenses/NOTICE", "gtrex-9.9.8.dist-info/METADATA",
])
def test_wheel_with_one_extra_member_fails(tmp_path, extra):
    members = wheel_members()
    members[extra] = "extra\n"
    path = write_wheel(tmp_path, members)
    assert [(f.location.rpartition("!")[2], f.what) for f in check_release.check_members(path)] \
        == [(extra, "member is not on the wheel allow-list")]


@pytest.mark.parametrize("missing", [
    "gtrex/__main__.py", "gtrex/py.typed", STEM + ".dist-info/licenses/LICENSE",
    STEM + ".dist-info/METADATA",
])
def test_wheel_with_one_missing_member_fails(tmp_path, missing):
    members = wheel_members()
    del members[missing]
    path = write_wheel(tmp_path, members)
    assert [(f.location.rpartition("!")[2], f.what) for f in check_release.check_members(path)] \
        == [(missing, "required wheel member is missing")]


@pytest.mark.parametrize("extra", [
    "tests/test_x.py", "tools/check_release.py", "docs/DECISIONS.md", "paper/NOTES.md",
    "src/gtrex/data.json", "examples/other.py",
])
def test_sdist_with_one_extra_member_fails(tmp_path, extra):
    members = sdist_members()
    members[STEM + "/" + extra] = "extra\n"
    path = write_sdist(tmp_path, members)
    assert [(f.location.rpartition("!")[2], f.what) for f in check_release.check_members(path)] \
        == [(STEM + "/" + extra, "member is not on the sdist allow-list")]


@pytest.mark.parametrize("missing", [
    "PKG-INFO", "LICENSE", "CHANGELOG.md", "examples/quickstart.py", "src/gtrex/verify.py",
])
def test_sdist_with_one_missing_member_fails(tmp_path, missing):
    members = sdist_members()
    del members[STEM + "/" + missing]
    path = write_sdist(tmp_path, members)
    assert [(f.location.rpartition("!")[2], f.what) for f in check_release.check_members(path)] \
        == [(STEM + "/" + missing, "required sdist member is missing")]


def test_member_folder_must_carry_the_version_of_the_file_name(tmp_path):
    path = write_wheel(tmp_path, wheel_members("gtrex-9.9.8"))
    whats = {f.what for f in check_release.check_members(path)}
    assert whats == {"member is not on the wheel allow-list", "required wheel member is missing"}
    path = write_sdist(tmp_path, sdist_members("gtrex-9.9.8"))
    whats = {f.what for f in check_release.check_members(path)}
    assert whats == {"member is not on the sdist allow-list", "required sdist member is missing"}


def test_member_that_is_a_link_or_a_duplicate_fails(tmp_path):
    members = sdist_members()
    del members[STEM + "/README.md"]
    path = write_sdist(tmp_path, members, links=[STEM + "/README.md"])
    assert [f.what for f in check_release.check_members(path)] == ["member is not a regular file"]
    path = tmp_path / (STEM + "-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as bundle:
        for member, text in wheel_members().items():
            bundle.writestr(member, text)
        with pytest.warns(UserWarning):
            bundle.writestr("gtrex/cli.py", "# second copy\n")
    assert [f.what for f in check_release.check_members(path)] == ["member appears 2 times"]


def test_term_in_the_header_fields_of_an_sdist_is_found(tmp_path):
    path = tmp_path / (STEM + ".tar.gz")
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as bundle:
        for index, (member, text) in enumerate(sdist_members().items()):
            data = text.encode("utf-8")
            info = tarfile.TarInfo(member)
            info.size = len(data)
            if index == 0:
                info.uname = "umbr"
            elif index == 1:
                info.gname = "Umbr"
            elif index == 2:
                info.pax_headers = {"comment": "the velmora ridge build"}
            bundle.addfile(info, io.BytesIO(data))
    names = list(sdist_members())
    where = check_release.redact(path.as_posix() + "!")
    findings = check_release.scan_archive(path, TERMS)
    assert sorted(findings) == sorted([
        Finding(where + names[0], 0, "private term 1 in the archive header"),
        Finding(where + names[1], 0, "private term 1 in the archive header"),
        Finding(where + names[2], 0, "private term 2 in the archive header"),
    ])
    assert "umbr" not in shown(findings).lower() and "velmora" not in shown(findings).lower()
    assert check_release.check_members(path) == []


def gzip_with_header(tar_bytes, *, name=b"", comment=b"", extra=b""):
    """A gzip file whose header holds the given name, comment and extra field."""
    flags = (0x04 if extra else 0) | (0x08 if name else 0) | (0x10 if comment else 0)
    header = b"\x1f\x8b\x08" + bytes([flags]) + b"\0\0\0\0\x02\xff"
    if extra:
        header += struct.pack("<H", len(extra)) + extra
    if name:
        header += name + b"\0"
    if comment:
        header += comment + b"\0"
    body = gzip.compress(tar_bytes, mtime=0)
    # gzip.compress writes a fixed ten-byte header with no optional field.
    assert body[3] == 0
    return header + body[10:]


def test_term_in_the_gzip_header_of_an_sdist_is_found(tmp_path):
    plain = write_sdist(tmp_path, sdist_members())
    tar_bytes = gzip.decompress(plain.read_bytes())
    where = check_release.redact((tmp_path / (STEM + ".tar.gz")).as_posix())
    for field, label in (("name", "private term 1"), ("comment", "private term 2"),
                         ("extra", "private term 1")):
        value = {"name": b"umbr_build.tar", "comment": b"the Velmora Ridge build",
                 "extra": b"XX\x08\x00umbr-box"}[field]
        path = tmp_path / (STEM + ".tar.gz")
        path.write_bytes(gzip_with_header(tar_bytes, **{field: value}))
        findings = check_release.scan_archive(path, TERMS)
        assert findings == [Finding(where, 0, label + " in the archive header")], field
        assert check_release.check_members(path) == []
        assert "umbr" not in shown(findings).lower()
    # A clean stored name is no finding, and a damaged header is an error.
    path.write_bytes(gzip_with_header(tar_bytes, name=STEM.encode() + b".tar"))
    assert check_release.scan_archive(path, TERMS) == []
    path.write_bytes(gzip_with_header(tar_bytes, name=b"unterminated")[:14])
    with pytest.raises(check_release.ARCHIVE_ERRORS):
        check_release.scan_archive(path, TERMS)


def test_term_in_the_comments_of_a_wheel_is_found(tmp_path):
    path = tmp_path / (STEM + "-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as bundle:
        for member, text in wheel_members().items():
            info = zipfile.ZipInfo(member)
            if member == "gtrex/cli.py":
                info.comment = b"built by umbr"
            bundle.writestr(info, text)
        bundle.comment = b"the Velmora Ridge build"
    where = check_release.redact(path.as_posix())
    assert sorted(check_release.scan_archive(path, TERMS)) == sorted([
        Finding(where, 0, "private term 2 in the archive header"),
        Finding(where + "!gtrex/cli.py", 0, "private term 1 in the archive header"),
    ])


def test_folder_entries_of_an_archive_are_scanned_and_checked(tmp_path):
    path = tmp_path / (STEM + "-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("gtrex/", "")
        bundle.writestr(STEM + ".dist-info/licenses/", "")
        for member, text in wheel_members().items():
            bundle.writestr(member, text)
    # Folders above the members of the allow-list are fine.
    assert check_release.scan_archive(path, TERMS) == []
    assert check_release.check_members(path) == []
    with zipfile.ZipFile(path, "a") as bundle:
        bundle.writestr("gtrex/umbr_data/", "")
    assert [f.what for f in check_release.scan_archive(path, TERMS)] == [
        "private term 1 in the name"]
    assert [(f.location.rpartition("!")[2], f.what)
            for f in check_release.check_members(path, TERMS)] == [
        ("gtrex/[term 1]_data/", "folder is not on the wheel allow-list")]

    path = write_sdist(tmp_path, sdist_members(), folders=[STEM, STEM + "/src/gtrex"])
    assert check_release.scan_archive(path, TERMS) == []
    assert check_release.check_members(path) == []
    path = write_sdist(tmp_path, sdist_members(), folders=[STEM + "/umbr_data"])
    assert [f.what for f in check_release.scan_archive(path, TERMS)] == [
        "private term 1 in the name"]
    assert [(f.location.rpartition("!")[2], f.what)
            for f in check_release.check_members(path, TERMS)] == [
        (STEM + "/[term 1]_data", "folder is not on the sdist allow-list")]


def test_wheel_member_that_is_a_symbolic_link_fails(tmp_path):
    path = tmp_path / (STEM + "-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as bundle:
        for member, text in wheel_members().items():
            info = zipfile.ZipInfo(member)
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            if member == "gtrex/py.typed":
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                text = "elsewhere"
            bundle.writestr(info, text)
    assert ("gtrex/py.typed", None) in check_release.read_archive(path)
    assert [(f.location.rpartition("!")[2], f.what)
            for f in check_release.check_members(path)] == [
        ("gtrex/py.typed", "member is not a regular file")]


def test_file_that_is_no_archive_is_refused(tmp_path):
    other = tmp_path / "notes.txt"
    other.write_text("text\n", encoding="utf-8")
    assert check_release.archive_kind(other) is None
    with pytest.raises(ValueError):
        check_release.check_members(other)
    with pytest.raises(ValueError):
        check_release.scan_archive(other)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

@pytest.fixture
def term_list(tmp_path, monkeypatch):
    listing = tmp_path / "private" / "terms.txt"
    listing.parent.mkdir()
    listing.write_text("# stand-ins\n\n{}\n{}\n".format(SHORT, NAME), encoding="utf-8")
    monkeypatch.setenv(check_release.TERMS_ENV, str(listing))
    return listing


def test_printed_findings_name_file_line_and_index_and_never_the_words(
        tmp_path, term_list, capsys):
    tree = tmp_path / "tree"
    (tree / "docs").mkdir(parents=True)
    (tree / "docs" / "notes_umbr.md").write_text(
        "one\nthe Velmora\nRidge sample\n", encoding="utf-8")
    dist = tmp_path / "dist"
    dist.mkdir()
    members = sdist_members()
    members[STEM + "/PKG-INFO"] += "Keywords: umbr\n"
    members[STEM + "/umbr.txt"] = "extra\n"
    write_sdist(dist, members)
    write_wheel(dist, wheel_members())
    status = check_release.main(
        ["--tree", str(tree), "--archives", str(dist / "*"), "--require-terms"])
    out, err = capsys.readouterr()
    assert status == 1
    lines = out.splitlines()
    assert "docs/notes_[term 1].md: private term 1 (line 3 of the term list) in the name" in lines
    assert "docs/notes_[term 1].md:2: private term 2 (line 4 of the term list)" in lines
    assert any(line.endswith("/PKG-INFO:4: private term 1 (line 3 of the term list)")
               for line in lines)
    assert any(line.endswith("/[term 1].txt: member is not on the sdist allow-list")
               for line in lines)
    assert lines[-1].startswith("check_release: 5 finding(s); ")
    assert "private terms: 2 loaded" in lines[-1]
    printed = (out + err).lower()
    assert SHORT.lower() not in printed and "velmora" not in printed


def test_clean_tree_and_archives_exit_zero(tmp_path, term_list, capsys):
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "README.md").write_text("An umbrella term.\n", encoding="utf-8")
    dist = tmp_path / "dist"
    dist.mkdir()
    write_wheel(dist, wheel_members())
    write_sdist(dist, sdist_members())
    assert check_release.main(
        ["--tree", str(tree), "--archives", str(dist / "*"), "--require-terms"]) == 0
    out = capsys.readouterr().out
    assert "0 finding(s)" in out and "2 archive(s)" in out


def test_archives_alone_do_not_scan_the_current_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(check_release.TERMS_ENV, raising=False)
    (tmp_path / "log.txt").write_text(profile_paths()["posix home"] + "\n", encoding="utf-8")
    dist = tmp_path / "dist"
    dist.mkdir()
    wheel = write_wheel(dist, wheel_members())
    monkeypatch.chdir(tmp_path)
    assert check_release.main(["--archives", str(wheel)]) == 0
    assert "pass skipped" in capsys.readouterr().out
    assert check_release.main([]) == 1
    assert "log.txt:1: user-profile path" in capsys.readouterr().out


def test_require_terms_fails_without_a_usable_term_list(tmp_path, monkeypatch, capsys):
    (tmp_path / "ok.txt").write_text("fine\n", encoding="utf-8")
    monkeypatch.delenv(check_release.TERMS_ENV, raising=False)
    assert check_release.main(["--tree", str(tmp_path)]) == 0
    assert check_release.main(["--tree", str(tmp_path), "--require-terms"]) == 2
    assert check_release.TERMS_ENV in capsys.readouterr().err
    monkeypatch.setenv(check_release.TERMS_ENV, str(tmp_path / "absent.txt"))
    assert check_release.main(["--tree", str(tmp_path)]) == 2
    empty = tmp_path / "empty.txt"
    empty.write_text("# only a comment\n\n", encoding="utf-8")
    monkeypatch.setenv(check_release.TERMS_ENV, str(empty))
    assert check_release.main(["--tree", str(tmp_path), "--require-terms"]) == 2
    assert "holds no term" in capsys.readouterr().err


def test_missing_archive_or_folder_and_unknown_file_kind_fail(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(check_release.TERMS_ENV, raising=False)
    assert check_release.main(["--archives", str(tmp_path / "dist" / "*")]) == 2
    assert check_release.main(["--tree", str(tmp_path / "absent")]) == 2
    other = tmp_path / "notes.zip"
    other.write_bytes(b"not an archive of ours")
    assert check_release.main(["--archives", str(other)]) == 1
    broken = tmp_path / (STEM + "-py3-none-any.whl")
    broken.write_bytes(b"not a zip file")
    assert check_release.main(["--archives", str(broken)]) == 1
    out = capsys.readouterr().out
    assert "not a wheel (.whl) or an sdist (.tar.gz)" in out
    assert "archive cannot be read (BadZipFile)" in out


def test_truncated_or_damaged_archive_is_a_finding_and_the_rest_is_still_reported(
        tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(check_release.TERMS_ENV, raising=False)
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "log.txt").write_text(profile_paths()["posix home"] + "\n", encoding="utf-8")
    dist = tmp_path / "dist"
    dist.mkdir()
    # An sdist that ends in the middle of a member (text that does not compress well).
    members = sdist_members()
    members[STEM + "/README.md"] = "\n".join(
        hashlib.sha256(str(number).encode("ascii")).hexdigest() for number in range(4000))
    sdist = write_sdist(dist, members)
    data = sdist.read_bytes()
    sdist.write_bytes(data[: len(data) // 2])
    # A wheel in which the bytes of one member are no compressed stream.
    wheel = dist / (STEM + "-py3-none-any.whl")
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as bundle:
        for member, text in wheel_members().items():
            bundle.writestr(member, text)
        start = bundle.getinfo("gtrex/cli.py").header_offset
    raw = bytearray(wheel.read_bytes())
    body = start + 30 + int.from_bytes(raw[start + 26:start + 28], "little") \
        + int.from_bytes(raw[start + 28:start + 30], "little")
    raw[body:body + 2] = b"\xff\xff"
    wheel.write_bytes(bytes(raw))

    status = check_release.main(["--tree", str(tree), "--archives", str(dist / "*")])
    out, err = capsys.readouterr()
    assert status == 1 and err == ""
    lines = out.splitlines()
    assert "log.txt:1: user-profile path" in lines
    assert any(line.endswith(".tar.gz: archive cannot be read (EOFError)") for line in lines)
    assert any(line.endswith(".whl: archive cannot be read (zlib.error)") for line in lines)
    assert lines[-1].startswith("check_release: 3 finding(s); 1 file(s) read")


def test_unexpected_error_ends_the_gate_without_a_traceback(
        tmp_path, term_list, monkeypatch, capsys):
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "a.txt").write_text("fine\n", encoding="utf-8")

    def broken(*args, **kwargs):
        raise RuntimeError("umbr at the velmora ridge")

    monkeypatch.setattr(check_release, "scan_tree", broken)
    assert check_release.main(["--tree", str(tree)]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err == "check_release: stopped by an unexpected error (RuntimeError)\n"


def test_gate_does_not_pass_when_there_is_no_file_to_read(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(check_release.TERMS_ENV, raising=False)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert check_release.main(["--tree", str(empty)]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "no file to read under" in err
    (empty / "a.txt").write_text("fine\n", encoding="utf-8")
    assert check_release.main(["--tree", str(empty)]) == 0


def test_release_gate_needs_the_wheel_and_the_sdist_of_one_version(tmp_path, term_list, capsys):
    dist = tmp_path / "dist"
    dist.mkdir()
    write_wheel(dist, wheel_members())
    gate = ["--archives", str(dist / "*"), "--require-terms"]
    assert check_release.main(gate) == 2
    assert "one wheel and one sdist of the same version" in capsys.readouterr().err
    # Without the release form a single archive can still be inspected.
    assert check_release.main(["--archives", str(dist / "*")]) == 0
    other = write_sdist(dist, sdist_members("gtrex-9.9.8"), name="gtrex-9.9.8.tar.gz")
    assert check_release.main(gate) == 2
    other.unlink()
    write_sdist(dist, sdist_members())
    assert check_release.main(gate) == 0
    # A second wheel, also one of the same version, is not a release pair.
    second = write_wheel(dist, wheel_members(), name=STEM + "-py2-none-any.whl")
    assert check_release.main(gate) == 2
    second.unlink()
    assert check_release.main(gate) == 0
    write_wheel(dist, wheel_members("gtrex-9.9.8"), name="gtrex-9.9.8-py3-none-any.whl")
    assert check_release.main(gate) == 2
    assert "2 wheel(s) and 1 sdist(s)" in capsys.readouterr().err


def test_release_gate_refuses_a_working_copy_that_differs_from_the_last_commit(
        tmp_path, term_list, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    run = git_repository(repo)
    (repo / "notes.md").write_text("the umbr run\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-q", "-m", "first")
    gate = ["--tree", str(repo), "--require-terms"]
    assert check_release.uncommitted_changes(repo) == 0
    assert check_release.main(gate) == 1
    # Edited and not committed: the last commit still holds the term.
    (repo / "notes.md").write_text("clean now\n", encoding="utf-8")
    assert check_release.uncommitted_changes(repo) == 1
    assert check_release.main(["--tree", str(repo)]) == 0
    capsys.readouterr()
    assert check_release.main(gate) == 2
    out, err = capsys.readouterr()
    assert out == "" and "1 tracked file(s)" in err and "differ from the last commit" in err
    run("add", ".")
    assert check_release.main(gate) == 2
    run("commit", "-q", "-m", "second")
    assert check_release.main(gate) == 0
    # Deleted and not committed.
    (repo / "notes.md").unlink()
    assert check_release.main(gate) == 2
    assert check_release.main(["--tree", str(repo)]) == 1
    assert "notes.md: tracked path is not a file in the working copy" in capsys.readouterr().out
    # An untracked file does not stop the gate; it is read.
    run("checkout", "-q", "--", "notes.md")
    (repo / "new.txt").write_text("fine\n", encoding="utf-8")
    assert check_release.main(gate) == 0
    assert "2 file(s) read" in capsys.readouterr().out
    # Outside a checkout there is no last commit to compare with.
    assert check_release.uncommitted_changes(tmp_path) is None


def test_release_gate_reads_the_last_commit_when_git_is_told_a_file_is_unchanged(
        tmp_path, term_list, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    run = git_repository(repo)
    (repo / "notes.md").write_text("clean text\n", encoding="utf-8")
    (repo / "other.md").write_text("also clean\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-q", "-m", "first")
    gate = ["--tree", str(repo), "--require-terms"]
    assert check_release.main(gate) == 0
    assert "2 file(s) read" in capsys.readouterr().out
    # The commit holds a term; git is told to ignore the file, and the
    # working copy shows clean text again.
    (repo / "notes.md").write_text("the umbr run\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-q", "-m", "second")
    run("update-index", "--assume-unchanged", "notes.md")
    (repo / "notes.md").write_text("clean text\n", encoding="utf-8")
    assert check_release.uncommitted_changes(repo) == 0
    assert check_release.main(["--tree", str(repo)]) == 0
    capsys.readouterr()
    assert check_release.main(gate) == 1
    out, err = capsys.readouterr()
    assert out.splitlines()[0] == \
        "notes.md (last commit):1: private term 1 (line 3 of the term list)"
    assert "3 file(s) read" in out and "umbr" not in (out + err).lower()
    run("update-index", "--no-assume-unchanged", "notes.md")
    run("update-index", "--skip-worktree", "notes.md")
    assert check_release.main(gate) == 1
    capsys.readouterr()


def test_release_gate_stops_when_git_cannot_read_the_checkout(
        tmp_path, term_list, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    run = git_repository(repo)
    (repo / "notes.md").write_text("clean text\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-q", "-m", "first")
    gate = ["--tree", str(repo), "--require-terms"]
    real = subprocess.run

    def failing(command, *args, **kwargs):
        if command[:1] == ["git"] and "status" in command:
            raise subprocess.CalledProcessError(128, command)
        return real(command, *args, **kwargs)

    monkeypatch.setattr(check_release.subprocess, "run", failing)
    assert check_release.main(gate) == 2
    assert "cannot compare the working copy" in capsys.readouterr().err

    def failing_read(command, *args, **kwargs):
        if command[:1] == ["git"] and "cat-file" in command:
            raise subprocess.CalledProcessError(128, command)
        return real(command, *args, **kwargs)

    monkeypatch.setattr(check_release.subprocess, "run", failing_read)
    assert check_release.main(gate) == 2
    assert "cannot read the last commit" in capsys.readouterr().err
    # Without --require-terms the commit is not read.
    assert check_release.main(["--tree", str(repo)]) == 0


def test_commit_metadata_and_messages_are_scanned_on_request(
        tmp_path, term_list, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    run = git_repository(repo)
    (repo / "a.txt").write_text("fine\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-q", "-m", "A first commit")
    gate = ["--tree", str(repo), "--commits", "HEAD"]
    assert check_release.main(gate) == 0
    assert ", 1 commit(s); private terms: 2 loaded" in capsys.readouterr().out
    (repo / "b.txt").write_text("fine\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-q", "-m", "A second commit\n\nwritten for the velmora\nridge sample",
        email="umbr@example.org")
    commit = run("rev-parse", "HEAD")[:12]

    status = check_release.main(gate)
    out, err = capsys.readouterr()
    assert status == 1
    lines = out.splitlines()
    assert lines[:-1] == [
        "commit {}: private term 1 (line 3 of the term list) in the author e-mail".format(commit),
        "commit {}: private term 1 (line 3 of the term list) in the committer e-mail".format(
            commit),
        "commit {}:3: private term 2 (line 4 of the term list) in the message".format(commit),
    ]
    assert lines[-1].startswith("check_release: 3 finding(s); 2 file(s) read")
    assert ", 2 commit(s); " in lines[-1]
    printed = (out + err).lower()
    assert "umbr" not in printed and "velmora" not in printed
    # Only the commits of the range are read.
    assert check_release.main(["--tree", str(repo), "--commits", "HEAD~1"]) == 0
    # Without --tree the repository is the current folder, and no file is read.
    monkeypatch.chdir(repo)
    assert check_release.main(["--commits", "HEAD~1..HEAD"]) == 1
    assert "3 finding(s); 0 file(s) read, 1 commit(s)" in capsys.readouterr().out
    # Without the option no commit is read.
    assert check_release.main(["--tree", str(repo)]) == 0
    capsys.readouterr()
    # A range that git cannot read, one that looks like an option, an empty one.
    for bad in ("no-such-branch", "--all", "HEAD..HEAD"):
        assert check_release.main(["--tree", str(repo), "--commits=" + bad]) == 2, bad
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("check_release: "), bad
    assert check_release.scan_commits(repo, "HEAD") == (2, [])


def test_tool_runs_as_a_script_with_a_legacy_console_encoding(tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "caf\u00e9_\u0141\u00f3d\u017a.txt").write_text(
        profile_paths()["windows"] + "\n", encoding="utf-8")
    env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="ascii")
    env.pop(check_release.TERMS_ENV, None)
    done = subprocess.run(
        [sys.executable, str(TOOL), "--tree", str(tree)],
        cwd=str(tmp_path), env=env, capture_output=True)
    assert done.returncode == 1, done.stderr
    assert b".txt:1: user-profile path" in done.stdout
    assert done.stdout.isascii()


# ---------------------------------------------------------------------------
# The tool itself, and the files this gate protects
# ---------------------------------------------------------------------------

#: Characters that look like nothing or like a space.  Written as escapes.
INVISIBLE = {
    "\u00a0": "no-break space", "\u00ad": "soft hyphen", "\u200b": "zero-width space",
    "\u202f": "narrow no-break space", "\u2060": "word joiner", "\ufeff": "byte order mark",
}


def test_no_tracked_text_file_holds_an_invisible_character_literally():
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout")
    listed = subprocess.run([git, "-C", str(ROOT), "ls-files", "-z"],
                            capture_output=True, check=True).stdout
    found = []
    for name in sorted(filter(None, listed.decode("utf-8").split("\0"))):
        path = ROOT / name
        if not path.is_file():
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.split("\n"), 1):
            found.extend("{}:{}: {}".format(name, number, what)
                         for char, what in INVISIBLE.items() if char in line)
    assert found == []


def test_tool_imports_only_the_standard_library():
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            imported.add(node.module.split(".")[0])
    assert imported and imported <= set(sys.stdlib_module_names)


def test_sdist_include_list_is_not_widened():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    block = re.search(r"\[tool\.hatch\.build\.targets\.sdist\]\s*include = \[(.*?)\]", text, re.S)
    assert block is not None
    assert re.findall(r'"([^"]+)"', block.group(1)) == [
        "/src", "/examples/quickstart.py", "/README.md", "/LICENSE", "/CHANGELOG.md"]
    wheel = re.search(r"\[tool\.hatch\.build\.targets\.wheel\]\s*packages = \[(.*?)\]", text, re.S)
    assert wheel is not None and re.findall(r'"([^"]+)"', wheel.group(1)) == ["src/gtrex"]


def test_export_audit_tests_name_an_encoding_for_every_text_file():
    """Those tests once read a UTF-8 report with the encoding of the locale."""
    module = ROOT / "tests" / "test_export_audit.py"
    bare = []
    for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in ("read_text", "write_text", "open"):
            continue
        binary = any(isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                     and "b" in arg.value for arg in node.args[:1])
        if node.func.attr == "open" and binary:
            continue
        if not any(keyword.arg == "encoding" for keyword in node.keywords):
            bare.append(node.lineno)
    assert bare == []
    assert "__file__).resolve()" in module.read_text(encoding="utf-8")
