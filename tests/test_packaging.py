"""Release 1.4.9 as a package: version, license, metadata, ``python -m gtrex``.

The version is written once, in ``src/gtrex/__init__.py``.  Everything else
that states it (the command line, the manifest, calibration reports, the
citation file, the changelog, the built archives) is checked against that
one place here.

The archive tests read a built wheel and sdist.  They look in ``dist/`` and
are skipped when it holds no archive of this version.  Set ``GTREX_DIST`` to
a folder to read the archives there instead; they are then required, which
is what the release gate and the ``package`` job of the workflow do.
"""

import email
import importlib.util
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

import gtrex
from gtrex import DEFAULT, PERMISSIVE, STRICT, cli

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
VERSION = "1.4.9"
REPOSITORY = "https://github.com/orhung/gtrex"
URLS = {
    "Homepage": REPOSITORY,
    "Source": REPOSITORY,
    "Changelog": REPOSITORY + "/blob/main/CHANGELOG.md",
    "Issues": REPOSITORY + "/issues",
}
# The name of the license of the releases through 1.1.0.  It is put together
# here so that this file does not contain it.
OLD_LICENSE = "".join(("apa", "che"))
MIT_TITLE = "MIT License"
# The text of that license below its copyright line, pinned here in full.
MIT_BODY = """
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
# The extras of pyproject.toml.  Nothing else may be a requirement.
EXTRAS = {
    "dev": ["pytest>=7.0", "ruff>=0.4"],
    "test": ["pytest>=7.0", "prov>=2.0"],
}

SOURCE = "The committee approved the budget on Tuesday. Two members were absent.\n"


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def load_toml(name):
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        tomllib = pytest.importorskip("tomli")
    return tomllib.loads(read(name))


def release_tool():
    """tools/check_release.py, loaded by path (it is not part of the package)."""
    module = sys.modules.get("check_release")
    if module is None:
        spec = importlib.util.spec_from_file_location(
            "check_release", ROOT / "tools" / "check_release.py"
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules["check_release"] = module
        spec.loader.exec_module(module)
    return module


def citation_field(name):
    """A top-level scalar of CITATION.cff, without its quotation marks."""
    found = re.findall(r"(?m)^{}: *(.+?) *$".format(re.escape(name)), read("CITATION.cff"))
    assert len(found) == 1, (name, found)
    return found[0].strip('"')


def changelog_sections():
    """Heading and body of each ``## `` section of CHANGELOG.md, in order."""
    parts = re.split(r"(?m)^## +(.+?) *$", read("CHANGELOG.md"))
    return list(zip(parts[1::2], parts[2::2], strict=True))


# ---------------------------------------------------------------------------
# One version
# ---------------------------------------------------------------------------


def test_the_package_says_1_4_9():
    assert gtrex.__version__ == VERSION
    # The tree under test, not an installed copy.
    assert Path(gtrex.__file__).resolve() == (SRC / "gtrex" / "__init__.py").resolve()


def test_the_version_is_written_in_one_place_only():
    assigned = {
        path.name: re.findall(r'(?m)^\s*__version__\s*=\s*(.+?)\s*$', path.read_text(encoding="utf-8"))
        for path in sorted((SRC / "gtrex").glob("*.py"))
    }
    assert {name: found for name, found in assigned.items() if found} == {
        "__init__.py": ['"{}"'.format(VERSION)]
    }
    # The command line, the manifest and the calibration report read that one name.
    assert cli.__version__ is gtrex.__version__
    project = load_toml("pyproject.toml")
    assert project["project"]["dynamic"] == ["version"]
    assert "version" not in project["project"]
    assert project["tool"]["hatch"]["version"] == {"path": "src/gtrex/__init__.py"}


def test_gtrex_version_prints_1_4_9(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out == VERSION + "\n"


def test_manifest_and_calibration_report_carry_the_version(tmp_path, capsys):
    claims = tmp_path / "claims.jsonl"
    claims.write_text(
        json.dumps({"id": "q1", "claim": "approved the budget", "source": SOURCE}) + "\n",
        encoding="utf-8",
    )
    manifest = tmp_path / "run.json"
    assert cli.main(["verify", str(claims), "-o", str(tmp_path / "out.jsonl"),
                     "--manifest", str(manifest)]) == 0
    assert json.loads(manifest.read_text(encoding="utf-8"))["tool"]["version"] == VERSION

    labels = tmp_path / "labels.jsonl"
    labels.write_text(
        "".join(
            json.dumps({"score": 0.70 + index / 200, "faithful": True, "group": str(index)})
            + "\n"
            for index in range(40)
        ),
        encoding="utf-8",
    )
    report = tmp_path / "calibration.json"
    assert cli.main(["calibrate", str(labels), "--method", "coverage", "-o", str(report)]) == 0
    assert json.loads(report.read_text(encoding="utf-8"))["gtrex_version"] == VERSION
    capsys.readouterr()


def test_citation_file_names_the_release():
    assert citation_field("version") == VERSION
    assert citation_field("license") == "MIT"
    assert citation_field("repository-code") == REPOSITORY
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", citation_field("date-released"))


def test_changelog_starts_with_1_4_9():
    sections = changelog_sections()
    headings = [heading for heading, _ in sections]
    assert headings[0] == VERSION
    # 1.1.0 is published: its heading no longer says otherwise.
    assert headings[1] == "1.1.0"
    assert not any("unreleased" in heading for heading in headings)


def test_release_date_is_the_day_of_the_upload():
    # 1.4.9 was uploaded to PyPI on 2026-12-06; the citation file carries
    # that date and no reminder to set it.
    assert citation_field("date-released") == "2026-12-06"
    assert "sets this date" not in read("CITATION.cff")
    # The changelog states no date of its own, as in every earlier entry.  If
    # the author adds one, it is the date of the citation file.
    dates = re.findall(r"(?m)^Released (\d{4}-\d{2}-\d{2})\.$", read("CHANGELOG.md"))
    assert dates in ([], [citation_field("date-released")])


def test_changelog_entry_states_the_license_and_the_unchanged_identity():
    entry = changelog_sections()[0][1]
    assert "MIT" in entry
    assert OLD_LICENSE in entry.lower() and "through 1.1.0" in entry
    # The built-in fingerprints are printed, and they are the ones of this tree.
    for name, policy in (("STRICT", STRICT), ("DEFAULT", DEFAULT), ("PERMISSIVE", PERMISSIVE)):
        row = "| {0} | `{1}` | `{1}` |".format(name, policy.fingerprint)
        assert row in entry, name
    assert "verifier revision stays {}".format(gtrex.VERIFIER_REVISION) in entry
    assert re.search(r"scorer revision\s+stays {}\b".format(gtrex.SCORER_REVISION), entry)
    assert (STRICT.fingerprint, DEFAULT.fingerprint, PERMISSIVE.fingerprint) == (
        "5d19090f1289b5d1", "e7f3cb264417247b", "1c08d07c06721bdd"
    )


@pytest.mark.parametrize("needle", [
    "gtrex sensitivity --marker-pattern",
    "gtrex repair --changes",
    "word_changes(claim, stored)",
    "gtrex calibrate",
    "paper/prov_export.py",
    "python -m gtrex",
    "opt-in",
    "replays",
    "matched across all 108 sections of the synthetic replay",
])
def test_changelog_entry_names_what_ships(needle):
    assert needle in changelog_sections()[0][1]


# ---------------------------------------------------------------------------
# python -m gtrex
# ---------------------------------------------------------------------------


def run_module(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["gtrex", *arguments])
    with pytest.raises(SystemExit) as stop:
        runpy.run_module("gtrex", run_name="__main__")
    return stop.value.code


def test_python_m_gtrex_version_in_process(monkeypatch, capsys):
    assert run_module(monkeypatch, "--version") == 0
    assert capsys.readouterr().out == VERSION + "\n"


def test_python_m_gtrex_is_the_same_command_line(monkeypatch, capsys):
    assert cli.main(["explain"]) == 0
    script = capsys.readouterr()
    assert run_module(monkeypatch, "explain") == 0
    module = capsys.readouterr()
    assert module.out == script.out and module.out
    assert module.err == script.err


def test_python_m_gtrex_returns_the_status_of_main(monkeypatch):
    seen = []

    def main(argv=None):
        seen.append(argv)
        return 7

    monkeypatch.setattr(cli, "main", main)
    assert run_module(monkeypatch, "verify", "nothing.jsonl") == 7
    assert seen == [None]


def test_python_m_gtrex_usage_error_is_status_2(monkeypatch, capsys):
    assert run_module(monkeypatch, "no-such-command") == 2
    assert capsys.readouterr().err.startswith("usage: gtrex ")


def test_importing_the_entry_module_runs_nothing(monkeypatch):
    def main(argv=None):
        raise AssertionError("the command line ran on import")

    monkeypatch.setattr(cli, "main", main)
    assert "gtrex.__main__" not in sys.modules
    try:
        module = importlib.import_module("gtrex.__main__")
        assert module.main is main
    finally:
        # Leave no trace: runpy warns about an entry module that is already imported.
        sys.modules.pop("gtrex.__main__", None)
        if "__main__" in vars(gtrex):
            delattr(gtrex, "__main__")


def test_python_m_gtrex_in_a_fresh_interpreter(tmp_path):
    # The path is set inside the child: an installed copy of the package, or
    # an interpreter that ignores PYTHONPATH, must not answer instead.
    program = (
        "import sys, runpy\n"
        "sys.path.insert(0, sys.argv.pop(1))\n"
        "runpy.run_module('gtrex', run_name='__main__', alter_sys=True)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", program, str(SRC), "--version"],
        capture_output=True, text=True, cwd=str(tmp_path), check=False,
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, VERSION + "\n", "")


# ---------------------------------------------------------------------------
# License
# ---------------------------------------------------------------------------


def test_license_file_is_the_mit_text():
    text = read("LICENSE")
    lines = text.splitlines()
    assert lines[0] == MIT_TITLE
    authors = re.findall(
        r'(?m)^  - family-names: "(.+)"\n    given-names: "(.+)"$', read("CITATION.cff")
    )
    # The software has one author, who holds the copyright.
    assert len(authors) == 1
    family, given = authors[0]
    assert lines[2] == "Copyright (c) 2026 {} {}".format(given, family)
    assert lines[2] == "Copyright (c) 2026 Orhun Gun"
    assert lines[1] == "" and lines[3] == ""
    # Every word of the grant, the condition and the disclaimer, in order.
    assert "\n".join(lines[3:]).split() == MIT_BODY.split()
    assert text.isascii() and text.endswith("SOFTWARE.\n")


def test_the_package_metadata_names_the_authors_of_the_citation_file():
    project = load_toml("pyproject.toml")["project"]
    authors = re.findall(
        r'(?m)^  - family-names: "(.+)"\n    given-names: "(.+)"$', read("CITATION.cff")
    )
    assert len(authors) == 1
    assert project["authors"] == [
        {"name": "{} {}".format(given, family)} for family, given in authors]
    assert "maintainers" not in project


def test_the_summary_does_not_call_the_thresholds_calibrated():
    # The default repair threshold was never calibrated; a calibration is the user's step.
    description = load_toml("pyproject.toml")["project"]["description"]
    assert "calibrated" not in description
    assert description.endswith("acceptance thresholds you can calibrate from labelled repairs.")


def test_project_and_documents_say_mit():
    project = load_toml("pyproject.toml")["project"]
    assert project["license"] == "MIT"
    assert project["license-files"] == ["LICENSE"]
    # A license expression replaces the license classifiers.
    assert not [line for line in project["classifiers"] if line.startswith("License")]
    assert citation_field("license") == "MIT"
    license_section = read("README.md").split("\n## License\n")[1]
    assert license_section.lstrip().startswith("MIT")
    rights = read("paper/README.md").split("\n## Rights\n")[1]
    assert "MIT license" in rights


def test_only_the_changelog_names_the_old_license():
    tool = release_tool()
    holders = []
    names = tool.tree_files(ROOT)
    for name in names:
        text = tool.decode((ROOT / name).read_bytes())
        if OLD_LICENSE in text.lower() or OLD_LICENSE in name.lower():
            holders.append(name)
    assert "LICENSE" in names and "tests/test_packaging.py" in names
    assert holders == ["CHANGELOG.md"]


# ---------------------------------------------------------------------------
# pyproject.toml
# ---------------------------------------------------------------------------


def test_project_table_keeps_the_1_1_0_promises():
    project = load_toml("pyproject.toml")["project"]
    assert project["name"] == "gtrex"
    assert project["dependencies"] == []
    assert project["requires-python"] == ">=3.10"
    minors = [
        line.rsplit(" ", 1)[1] for line in project["classifiers"]
        if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", line)
    ]
    assert minors == ["3.10", "3.11", "3.12", "3.13", "3.14"]
    assert project["scripts"] == {"gtrex": "gtrex.cli:main"}
    assert project["readme"] == "README.md"


def test_extras_are_for_development_and_tests_only():
    extras = load_toml("pyproject.toml")["project"]["optional-dependencies"]
    assert extras == EXTRAS


def test_project_urls_are_rooted_at_the_repository_the_paper_prints():
    project = load_toml("pyproject.toml")["project"]
    assert project["urls"] == URLS
    assert all(url == REPOSITORY or url.startswith(REPOSITORY + "/") for url in URLS.values())
    assert "URLs are added once" not in read("pyproject.toml")


def test_sdist_include_list_is_not_widened():
    targets = load_toml("pyproject.toml")["tool"]["hatch"]["build"]["targets"]
    assert targets["sdist"] == {
        "include": ["/src", "/examples/quickstart.py", "/README.md", "/LICENSE", "/CHANGELOG.md"]
    }
    assert targets["wheel"] == {"packages": ["src/gtrex"]}


def test_archive_allow_list_matches_the_package_folder():
    tool = release_tool()
    present = {
        path.name for path in (SRC / "gtrex").iterdir()
        if path.is_file() and path.suffix != ".pyc"
    }
    required = set(tool._MODULES)
    assert "__main__.py" in required
    assert required == present, sorted(required ^ present)
    assert tool.WHEEL_OPTIONAL == frozenset()


def test_the_package_imports_only_the_standard_library():
    import ast

    names = getattr(sys, "stdlib_module_names", None)
    if names is None:
        pytest.skip("needs sys.stdlib_module_names")
    foreign = set()
    for path in sorted((SRC / "gtrex").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                roots = [(node.module or "").split(".")[0]]
            else:
                continue
            foreign.update(
                (path.name, root) for root in roots if root not in names and root != "gtrex"
            )
    assert foreign == set()


# ---------------------------------------------------------------------------
# The workflow
# ---------------------------------------------------------------------------


def workflow_job(name):
    """The text of one job of the workflow (its lines, without the job key)."""
    text = read(".github/workflows/ci.yml")
    jobs = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([A-Za-z_][A-Za-z0-9_-]*):\n", jobs)
    found = dict(zip(parts[1::2], parts[2::2], strict=True))
    assert name in found, sorted(found)
    return found[name]


def test_workflow_keeps_the_test_matrix():
    job = workflow_job("test")
    assert "os: [ubuntu-latest, windows-latest, macos-latest]" in job
    assert 'python-version: ["3.10", "3.11", "3.12", "3.13", "3.14"]' in job
    assert "pip uninstall -y pytest ruff" in job
    # The lint step covers what the release gate lints.
    assert "- run: ruff check src tests examples tools paper/prov_export.py skills/gtrex/scripts\n" in job
    assert (ROOT / "paper" / "prov_export.py").is_file()


def test_workflow_has_a_package_job_with_every_step_of_the_gate():
    job = workflow_job("package")
    steps = [
        "python -m build",
        "twine check --strict dist/*",
        "python tools/check_release.py --tree . --archives dist/*",
        "gtrex --version",
        "python -m gtrex --version",
        "gtrex verify",
        'pip install ".[test]"',
        "tests/test_prov_export.py",
    ]
    positions = [job.find(step) for step in steps]
    assert -1 not in positions, [s for s, p in zip(steps, positions, strict=True) if p < 0]
    assert positions == sorted(positions)
    assert 'GTREX_REQUIRE_PROV: "1"' in job
    assert "GTREX_DIST: dist" in job
    assert "matrix" not in job
    # Nothing in the job uploads or publishes.
    assert not re.search(r"twine upload|pypi-publish|id-token", job)
    assert "contents: read" in read(".github/workflows/ci.yml")


# ---------------------------------------------------------------------------
# The built archives
# ---------------------------------------------------------------------------


def archives():
    """``(wheel, sdist)`` of this version, or a skip when ``dist/`` has none."""
    named = os.environ.get("GTREX_DIST", "").strip()
    folder = Path(named) if named else ROOT / "dist"
    wheel = folder / "gtrex-{}-py3-none-any.whl".format(VERSION)
    sdist = folder / "gtrex-{}.tar.gz".format(VERSION)
    missing = [path.name for path in (wheel, sdist) if not path.is_file()]
    if missing and named:
        pytest.fail("GTREX_DIST is set and has no {}".format(" or ".join(missing)))
    if missing:
        pytest.skip("no built {} archives in dist/ (set GTREX_DIST)".format(VERSION))
    return wheel, sdist


def wheel_member(wheel, name):
    with zipfile.ZipFile(wheel) as archive:
        return archive.read(name).decode("utf-8")


def sdist_member(sdist, name):
    with tarfile.open(sdist, "r:gz") as archive:
        return archive.extractfile(archive.getmember(name)).read().decode("utf-8")


def metadata_texts():
    wheel, sdist = archives()
    return {
        "wheel": wheel_member(wheel, "gtrex-{}.dist-info/METADATA".format(VERSION)),
        "sdist": sdist_member(sdist, "gtrex-{}/PKG-INFO".format(VERSION)),
    }


def requirement_pairs(message):
    """(requirement, marker) of every Requires-Dist line, without blanks, one kind of quote."""
    pairs = []
    for line in message.get_all("Requires-Dist") or []:
        requirement, _, marker = line.partition(";")
        pairs.append(("".join(requirement.split()), "".join(marker.split()).replace("'", '"')))
    return sorted(pairs)


def check_metadata(text):
    """The assertions both archives must satisfy; also run on invented text below."""
    message = email.message_from_string(text)
    assert message["Name"] == "gtrex"
    assert message["Version"] == VERSION
    assert message["License-Expression"] == "MIT"
    assert message.get_all("License-File") == ["LICENSE"]
    assert message["License"] is None
    assert message["Requires-Python"] == ">=3.10"
    urls = dict(line.split(", ", 1) for line in message.get_all("Project-URL") or [])
    assert urls == URLS
    assert len(message.get_all("Project-URL")) == 4
    # Each requirement belongs to one extra and to nothing else: the whole
    # marker is compared, so a marker that also holds without the extra fails.
    assert requirement_pairs(message) == sorted(
        (requirement, 'extra=="{}"'.format(extra))
        for extra, listed in EXTRAS.items() for requirement in listed
    )
    assert sorted(message.get_all("Provides-Extra") or []) == ["dev", "test"]
    assert not [line for line in message.get_all("Classifier") if line.startswith("License")]
    assert message["Description-Content-Type"] == "text/markdown"
    assert OLD_LICENSE not in text.lower()


GOOD_METADATA = (
    "Metadata-Version: 2.4\n"
    "Name: gtrex\n"
    "Version: 1.4.9\n"
    "Project-URL: Homepage, https://github.com/orhung/gtrex\n"
    "Project-URL: Source, https://github.com/orhung/gtrex\n"
    "Project-URL: Changelog, https://github.com/orhung/gtrex/blob/main/CHANGELOG.md\n"
    "Project-URL: Issues, https://github.com/orhung/gtrex/issues\n"
    "License-Expression: MIT\n"
    "License-File: LICENSE\n"
    "Classifier: Programming Language :: Python :: 3\n"
    "Requires-Python: >=3.10\n"
    "Provides-Extra: dev\n"
    "Requires-Dist: pytest>=7.0; extra == 'dev'\n"
    "Requires-Dist: ruff>=0.4; extra == 'dev'\n"
    "Provides-Extra: test\n"
    "Requires-Dist: prov>=2.0; extra == 'test'\n"
    "Requires-Dist: pytest>=7.0; extra == 'test'\n"
    "Description-Content-Type: text/markdown\n"
    "\n"
    "An invented description.\n"
)


def test_metadata_check_accepts_the_expected_form():
    check_metadata(GOOD_METADATA)


@pytest.mark.parametrize("old, new", [
    ("Version: 1.4.9\n", "Version: 1.1.0\n"),
    ("License-Expression: MIT\n", "License-Expression: {}-2.0\n".format(OLD_LICENSE.title())),
    ("License-Expression: MIT\n", "License: MIT\n"),
    ("License-File: LICENSE\n", ""),
    ("Requires-Python: >=3.10\n", "Requires-Python: >=3.9\n"),
    ("Project-URL: Issues, https://github.com/orhung/gtrex/issues\n", ""),
    ("Project-URL: Source, https://github.com/orhung/gtrex\n",
     "Project-URL: Source, https://example.org/elsewhere\n"),
    ("Requires-Dist: prov>=2.0; extra == 'test'\n", "Requires-Dist: prov>=2.0\n"),
    ("Requires-Dist: prov>=2.0; extra == 'test'\n",
     "Requires-Dist: prov>=2.0; extra == 'test' or python_version >= '3.10'\n"),
    ("Requires-Dist: prov>=2.0; extra == 'test'\n", "Requires-Dist: prov>=1.0; extra == 'test'\n"),
    ("Requires-Dist: prov>=2.0; extra == 'test'\n",
     "Requires-Dist: prov>=2.0; extra == 'test'\nRequires-Dist: requests; extra == 'test'\n"),
    ("Requires-Dist: ruff>=0.4; extra == 'dev'\n", ""),
    ("Provides-Extra: test\n", "Provides-Extra: test\nProvides-Extra: prov\n"),
    ("Classifier: Programming Language :: Python :: 3\n",
     "Classifier: License :: OSI Approved :: MIT License\n"),
])
def test_metadata_check_refuses_each_wrong_field(old, new):
    assert GOOD_METADATA.count(old) == 1
    with pytest.raises(AssertionError):
        check_metadata(GOOD_METADATA.replace(old, new))


@pytest.mark.parametrize("kind", ["wheel", "sdist"])
def test_built_archive_metadata(kind):
    check_metadata(metadata_texts()[kind])


def test_built_archives_agree_on_the_metadata():
    texts = metadata_texts()
    assert texts["wheel"] == texts["sdist"]


def test_built_archives_carry_the_license_and_the_entry_points():
    wheel, sdist = archives()
    info = "gtrex-{}.dist-info/".format(VERSION)
    top = "gtrex-{}/".format(VERSION)
    license_text = read("LICENSE")
    assert wheel_member(wheel, info + "licenses/LICENSE") == license_text
    assert sdist_member(sdist, top + "LICENSE") == license_text
    assert license_text.startswith(MIT_TITLE + "\n")
    assert wheel_member(wheel, info + "entry_points.txt").split() == [
        "[console_scripts]", "gtrex", "=", "gtrex.cli:main",
    ]
    entry = (SRC / "gtrex" / "__main__.py").read_text(encoding="utf-8")
    assert wheel_member(wheel, "gtrex/__main__.py") == entry
    assert sdist_member(sdist, top + "src/gtrex/__main__.py") == entry
    for text in (wheel_member(wheel, "gtrex/__init__.py"),
                 sdist_member(sdist, top + "src/gtrex/__init__.py")):
        assert '__version__ = "{}"'.format(VERSION) in text
    assert sdist_member(sdist, top + "CHANGELOG.md") == read("CHANGELOG.md")
    assert "Root-Is-Purelib: true" in wheel_member(wheel, info + "WHEEL")
    assert "Tag: py3-none-any" in wheel_member(wheel, info + "WHEEL")


def test_built_archives_hold_exactly_the_files_of_the_package_folder():
    """The allow-lists permit an optional module; the archives may hold it only if the tree does."""
    wheel, sdist = archives()
    source = {
        path.name: path.read_bytes() for path in (SRC / "gtrex").iterdir()
        if path.is_file() and path.suffix != ".pyc"
    }
    with zipfile.ZipFile(wheel) as archive:
        in_wheel = {
            name[len("gtrex/"):]: archive.read(name) for name in archive.namelist()
            if name.startswith("gtrex/") and not name.endswith("/")
        }
    top = "gtrex-{}/src/gtrex/".format(VERSION)
    with tarfile.open(sdist, "r:gz") as archive:
        in_sdist = {
            member.name[len(top):]: archive.extractfile(member).read()
            for member in archive if member.isfile() and member.name.startswith(top)
        }
    assert sorted(in_wheel) == sorted(source)
    assert sorted(in_sdist) == sorted(source)
    assert in_wheel == source and in_sdist == source


def test_built_archives_pass_the_member_lists_of_the_hygiene_gate():
    tool = release_tool()
    for archive in archives():
        assert [str(finding) for finding in tool.check_members(archive)] == []
        assert [str(finding) for finding in tool.scan_archive(archive)] == []


def test_built_wheel_runs_from_the_archive(tmp_path):
    """The wheel as built, on a path of its own: version and one synthetic verify."""
    wheel, _ = archives()
    # A folder name outside ASCII, and below a child that uses the encoding of
    # the locale: the path the child reports must not depend on that encoding.
    site = tmp_path / "site_caf\u00e9_\u0141\u00f3d\u017a"
    try:
        site.mkdir()
    except (OSError, UnicodeError):
        site = tmp_path / "site"
        site.mkdir()
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(site)
    claims = tmp_path / "claims.jsonl"
    claims.write_text(
        json.dumps({"id": "q1", "claim": "approved the budget", "source": SOURCE}) + "\n"
        + json.dumps({"id": "q2", "claim": "rejected the budget", "source": SOURCE}) + "\n",
        encoding="utf-8",
    )
    program = (
        "import json, sys, runpy\n"
        "sys.path.insert(0, sys.argv.pop(1))\n"
        "import gtrex\n"
        "sys.stderr.write(json.dumps(gtrex.__file__) + '\\n')\n"
        "runpy.run_module('gtrex', run_name='__main__', alter_sys=True)\n"
    )
    environment = dict(os.environ, PYTHONUTF8="0")
    environment.pop("PYTHONIOENCODING", None)

    def run(*arguments):
        return subprocess.run(
            [sys.executable, "-c", program, str(site), *arguments],
            capture_output=True, cwd=str(tmp_path), env=environment, check=False,
        )

    done = run("--version")
    assert done.returncode == 0 and done.stdout.decode("ascii").split() == [VERSION]
    # json.dumps writes ASCII only, so every locale encoding gives the same bytes.
    imported = Path(json.loads(done.stderr.decode("ascii").splitlines()[0]))
    assert imported.resolve() == (site / "gtrex" / "__init__.py").resolve()

    done = run("verify", "claims.jsonl", "-o", "certified.jsonl")
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    lines = io.StringIO((tmp_path / "certified.jsonl").read_text(encoding="utf-8")).readlines()
    verdicts = [json.loads(line)["gtrex"]["grounded"] for line in lines]
    assert verdicts == [True, False]
