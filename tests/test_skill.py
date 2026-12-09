"""The agent skill in skills/gtrex, and the manifests that install it.

The skill tells a coding agent how to wire gtrex into a pipeline.  What it
names has to exist and work in this tree:

* the front matter follows the Agent Skills format and its limits;
* every file the skill or a manifest names exists;
* every ``gtrex`` command and option the skill names is in the ``--help`` of
  that command, and every command line printed in a code block parses;
* the options of the skill's scripts and of ``paper/prov_export.py`` are in
  their ``--help``;
* every Python block is a marked example and runs as printed;
* the numbers the skill states are the ones the code has;
* the scripts read only, use only the standard library and gate as stated;
* the manifests are valid JSON, point at the skill, and agree with the
  install commands of docs/guide.md;
* nothing of it reaches the wheel or the sdist, and it passes the hygiene
  scan.

All text is invented.
"""

import ast
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

import gtrex
from gtrex import (
    DEFAULT,
    DEFAULT_POLARITY_TOKENS,
    DEFAULT_REPAIR_THRESHOLD,
    PERMISSIVE,
    STRICT,
    LadderProfile,
    Manifest,
    Policy,
    Verifier,
)
from gtrex.cli import build_parser, main
from gtrex.conformal import _required_examples

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "gtrex"
EXTENSION = ROOT / "gemini-extension.json"
REPOSITORY = "https://github.com/orhung/gtrex"
OWNER_REPO = "orhung/gtrex"

SPEC_FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
_MARK = re.compile(r"<!-- example: ([a-z0-9-]+) -->")
_FENCE = re.compile(r"```([A-Za-z0-9_+-]*)[ \t]*")
_OPTION = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")
_LINK = re.compile(r"\]\(([^)#\s]+)\)")


def skill_files():
    return sorted(path for path in SKILL.rglob("*") if path.is_file()
                  and "__pycache__" not in path.parts)


def documents():
    return sorted(SKILL.rglob("*.md"))


def read(path):
    return Path(path).read_text(encoding="utf-8")


def name_of(path):
    return Path(path).relative_to(ROOT).as_posix()


def front_matter(text):
    """The front matter of SKILL.md as a dict, and the body after it.

    Only the forms the file uses are read: ``key: value`` and one level of
    ``key:`` followed by indented ``key: value`` lines.  Values may be quoted.
    """
    assert text.startswith("---\n")
    end = text.index("\n---\n", 4)
    fields, current = {}, None
    for line in text[4:end].split("\n"):
        if not line.strip():
            continue
        if line.startswith("  "):
            assert current is not None, line
            key, _, value = line.strip().partition(":")
            fields[current][key.strip()] = value.strip().strip('"')
            continue
        key, separator, value = line.partition(":")
        assert separator, line
        value = value.strip()
        if value:
            fields[key.strip()] = value.strip('"')
            current = None
        else:
            fields[key.strip()] = {}
            current = key.strip()
    return fields, text[end + len("\n---\n"):]


def fenced_blocks(text):
    """``(name, language, body)`` of every fenced block; name from the line above."""
    lines = text.split("\n")
    blocks, index = [], 0
    while index < len(lines):
        opened = _FENCE.fullmatch(lines[index])
        if opened is None:
            index += 1
            continue
        mark = _MARK.fullmatch(lines[index - 1]) if index else None
        close = index + 1
        while lines[close] != "```":
            close += 1
        blocks.append((mark.group(1) if mark else None, opened.group(1),
                       "\n".join(lines[index + 1:close]) + "\n"))
        index = close + 1
    return blocks


def subcommands():
    parser = build_parser()
    action = next(action for action in parser._actions if isinstance(action.choices, dict))
    return parser, action.choices


def help_options(argv, capsys):
    """The options that ``gtrex ARGV --help`` prints."""
    with pytest.raises(SystemExit) as stop:
        main([*argv, "--help"])
    assert stop.value.code == 0
    return set(_OPTION.findall(capsys.readouterr().out))


def script_help_options(path):
    """The options that ``python PATH --help`` prints, run in a fresh interpreter."""
    done = subprocess.run(
        [sys.executable, str(path), "--help"], capture_output=True, text=True,
        encoding="utf-8", timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return set(_OPTION.findall(done.stdout))


def load_script(name):
    path = SKILL / "scripts" / name
    spec = importlib.util.spec_from_file_location("skill_" + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------
# Front matter and layout
# --------------------------------------------------------------------------


def test_front_matter_follows_the_agent_skills_format():
    fields, body = front_matter(read(SKILL / "SKILL.md"))
    assert set(fields) <= SPEC_FIELDS, sorted(set(fields) - SPEC_FIELDS)
    assert {"name", "description"} <= set(fields)
    name = fields["name"]
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) and len(name) <= 64
    assert name == SKILL.name
    assert "anthropic" not in name and "claude" not in name
    description = fields["description"]
    assert 1 <= len(description) <= 1024, len(description)
    assert "<" not in description and ">" not in description
    assert 1 <= len(fields["compatibility"]) <= 500
    assert fields["license"] == "MIT"
    assert "allowed-tools" not in fields          # nothing is pre-approved
    assert all(isinstance(value, str) for value in fields["metadata"].values())
    assert fields["metadata"]["version"] == gtrex.__version__
    assert fields["metadata"]["repository"] == REPOSITORY
    assert body.strip()


@pytest.mark.parametrize("words", [
    ("extract",), ("quotation",), ("evidence",), ("citation",), ("provenance",),
    ("grounding",), ("hallucinated",), ("audit",), ("language model", "llm"),
])
def test_description_names_what_should_trigger_the_skill(words):
    description = front_matter(read(SKILL / "SKILL.md"))[0]["description"].lower()
    assert any(word in description for word in words), words


def test_skill_body_stays_within_the_recommended_size():
    text = read(SKILL / "SKILL.md")
    _, body = front_matter(text)
    assert len(text.split("\n")) < 500
    # About four characters per token; the recommendation is under 5,000 tokens.
    assert len(body) / 4 < 5000, len(body)


def test_reference_files_are_one_level_deep_and_long_ones_have_contents():
    for path in documents():
        relative = path.relative_to(SKILL)
        assert len(relative.parts) <= 2, relative
        if path.name != "SKILL.md":
            assert relative.parts[0] == "references", relative
            assert read(path).split("\n")[2].startswith("Contents:"), relative


def test_every_file_the_skill_names_exists():
    named = set()
    for path in documents():
        text = read(path)
        for target in _LINK.findall(text):
            if target.startswith("http"):
                continue
            resolved = (path.parent / target).resolve()
            assert resolved.is_file(), (name_of(path), target)
            # Links from a reference file stay among the references.
            if path.name != "SKILL.md":
                assert resolved.parent == path.parent, (name_of(path), target)
            named.add(resolved)
        for script in re.findall(r"scripts/[a-z_]+\.py", text):
            assert (SKILL / script).is_file(), (name_of(path), script)
        for repository_file in re.findall(r"paper/[a-z_]+\.py", text):
            assert (ROOT / repository_file).is_file(), (name_of(path), repository_file)
    # Every reference file is reached from SKILL.md.
    references = {path.resolve() for path in (SKILL / "references").glob("*.md")}
    assert references and references <= named


def test_skill_files_are_utf8_with_lf_line_ends():
    for path in [*skill_files(), EXTENSION]:
        data = path.read_bytes()
        data.decode("utf-8")
        assert b"\r" not in data, name_of(path)
        assert data.endswith(b"\n"), name_of(path)


# --------------------------------------------------------------------------
# Commands and options
# --------------------------------------------------------------------------


SCRIPTS = ("gate.py", "survey.py", "prov_export.py")


def _scripts_in(text):
    return [script for script in SCRIPTS if script in text]


def _paragraphs(text):
    """``(paragraph, heading)`` for each run of non-blank lines, with its ``## `` heading."""
    heading, found = None, []
    for paragraph in re.split(r"\n\s*\n", text):
        for line in paragraph.split("\n"):
            if line.startswith("## "):
                heading = line[3:].strip()
        found.append((paragraph, heading))
    return found


def test_every_option_the_skill_names_is_in_the_help_of_its_command(capsys):
    """Each option belongs to the program named with it, and is in its ``--help``.

    A line that names a script, or one ``gtrex`` command, is checked against
    that program.  In the command reference, the section of a command is
    checked against that command.  Any other option must be an option of
    gtrex, or of a script that the same paragraph names.
    """
    _, commands = subcommands()
    known = {name: help_options([name], capsys) for name in commands}
    known["gate.py"] = script_help_options(SKILL / "scripts" / "gate.py")
    known["survey.py"] = script_help_options(SKILL / "scripts" / "survey.py")
    known["prov_export.py"] = script_help_options(ROOT / "paper" / "prov_export.py")
    every_gtrex_option = set().union(*(known[name] for name in commands))
    every_gtrex_option |= help_options([], capsys)
    pattern = re.compile(r"\bgtrex ({})\b".format("|".join(map(re.escape, commands))))
    checked = 0
    for path in documents():
        reference = path.name == "commands.md"
        for paragraph, heading in _paragraphs(read(path)):
            for line in paragraph.split("\n"):
                options = _OPTION.findall(line)
                if not options:
                    continue
                named = _scripts_in(line)
                mentioned = set(pattern.findall(line))
                if named:
                    assert len(named) == 1, line
                    tool, allowed = named[0], known[named[0]]
                elif reference and heading in commands:
                    tool, allowed = heading, known[heading]
                elif mentioned:
                    assert len(mentioned) == 1, line
                    tool = mentioned.pop()
                    allowed = known[tool]
                else:
                    tool = None
                    allowed = every_gtrex_option.union(
                        *(known[script] for script in _scripts_in(paragraph)))
                for option in options:
                    assert option in allowed, (name_of(path), tool, option, line)
                    checked += 1
    assert checked >= 40, checked


def test_every_gtrex_command_line_in_a_code_block_parses():
    parser, commands = subcommands()
    lines = []
    for path in documents():
        for _, language, body in fenced_blocks(read(path)):
            if language not in ("bash", "yaml"):
                continue
            for line in body.split("\n"):
                words = shlex.split(line.strip(), comments=True) if line.strip() else []
                if words[:1] == ["gtrex"]:
                    lines.append((name_of(path), words))
    for where, words in lines:
        assert words[1] in commands, (where, words)
        assert callable(parser.parse_args(words[1:]).func), (where, words)
    named = {words[1] for _, words in lines}
    assert named == set(commands), sorted(set(commands) - named)


def test_python_m_gtrex_and_the_version_check_are_what_the_package_offers(capsys):
    text = "\n".join(read(path) for path in documents())
    assert "python -m gtrex --version" in text
    assert (ROOT / "src" / "gtrex" / "__main__.py").is_file()
    with pytest.raises(SystemExit):
        main(["--version"])
    assert capsys.readouterr().out.strip() == gtrex.__version__
    assert 'python -c "import gtrex; print(gtrex.__version__, gtrex.__file__)"' in text


def test_the_pinned_requirement_is_this_release():
    text = "\n".join(read(path) for path in documents())
    pins = set(re.findall(r"gtrex==([0-9][0-9.]*[0-9])", text))
    assert pins == {gtrex.__version__}


# --------------------------------------------------------------------------
# The examples run as printed
# --------------------------------------------------------------------------


def python_examples():
    found = []
    for path in documents():
        for name, language, _ in fenced_blocks(read(path)):
            if language == "python":
                found.append((name_of(path), name))
    return found


def test_every_python_block_is_a_named_example():
    found = python_examples()
    assert found and all(name is not None for _, name in found), found
    names = [name for _, name in found]
    assert len(names) == len(set(names))
    for path in documents():
        text = read(path)
        marks = [line for line in text.split("\n") if _MARK.fullmatch(line)]
        assert len(marks) == len([b for b in fenced_blocks(text) if b[0] is not None])


@pytest.mark.parametrize("document, name", python_examples())
def test_the_example_runs_as_printed(document, name, tmp_path, monkeypatch):
    (body,) = [body for label, _, body in fenced_blocks(read(ROOT / document))
               if label == name]
    monkeypatch.chdir(tmp_path)
    code = compile(body, "{}:{}".format(document, name), "exec")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        exec(code, {"__name__": "skill_example"})


def test_the_python_wiring_writes_what_the_gate_and_the_prov_export_read(
    tmp_path, monkeypatch
):
    (body,) = [body for label, _, body in fenced_blocks(read(SKILL / "SKILL.md"))
               if label == "wire-python"]
    monkeypatch.chdir(tmp_path)
    exec(compile(body, "wire-python", "exec"), {"__name__": "skill_example"})
    gate = load_script("gate.py")
    status, result = gate.gate(gate.build_parser().parse_args([
        "run.json", "--min-share", "0.5", "--expect-policy", DEFAULT.fingerprint,
        "--certified", "certified.jsonl",
    ]))
    assert status == 0 and result["not_grounded_ids"] == ["r2"]
    # `gtrex verify` on the same records gives the same certificates.
    rows = [json.loads(line) for line in
            (tmp_path / "certified.jsonl").read_text(encoding="utf-8").splitlines()]
    (tmp_path / "again.jsonl").write_text("".join(
        json.dumps({key: value for key, value in row.items() if key != "gtrex"}) + "\n"
        for row in rows), encoding="utf-8")
    assert main(["verify", "again.jsonl", "-o", "again_certified.jsonl"]) == 0
    again = [json.loads(line)["gtrex"] for line in
             (tmp_path / "again_certified.jsonl").read_text(encoding="utf-8").splitlines()]
    assert again == [row["gtrex"] for row in rows]
    exported = subprocess.run(
        [sys.executable, str(ROOT / "paper" / "prov_export.py"), "certified.jsonl",
         "run.json", "-o", "run.prov.json"],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert exported.returncode == 0, exported.stderr
    assert json.loads((tmp_path / "run.prov.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# What the skill states equals what the code does
# --------------------------------------------------------------------------


def skill_text():
    return " ".join(" ".join(read(path) for path in documents()).split())


def test_the_numbers_the_skill_states_are_the_code_s():
    text = skill_text()
    assert "`DEFAULT_REPAIR_THRESHOLD`, 0.65" in text and DEFAULT_REPAIR_THRESHOLD == 0.65
    needed = _required_examples(0.05, 0.05)
    assert needed == 59
    assert "at least {} independent examples".format(needed) in text
    assert "{} English watched words".format(len(DEFAULT_POLARITY_TOKENS)) in text
    assert "(`min_repair_coverage`, {})".format(Policy().min_repair_coverage) in text
    assert "(`max_source_expansion`, {})".format(Policy().max_source_expansion) in text
    for policy in (STRICT, DEFAULT, PERMISSIVE):
        assert "`{}`".format(policy.fingerprint) in text
    for fingerprint in re.findall(r"\b[0-9a-f]{16}\b", text):
        assert fingerprint in {STRICT.fingerprint, DEFAULT.fingerprint,
                               PERMISSIVE.fingerprint}, fingerprint


def test_the_skill_policy_table_equals_the_builtin_policies():
    text = read(SKILL / "references" / "records-and-policies.md")
    rows = re.findall(r"^\| `(STRICT|DEFAULT|PERMISSIVE)` \| (.+) \|$", text, re.M)
    assert [name for name, _ in rows] == ["STRICT", "DEFAULT", "PERMISSIVE"]
    for name, rest in rows:
        policy = {"STRICT": STRICT, "DEFAULT": DEFAULT, "PERMISSIVE": PERMISSIVE}[name]
        cells = [cell.strip().strip("`") for cell in rest.split("|")]
        ladder = policy.resolved_ladder()
        assert cells == [
            ladder.tiers[policy.acceptance_index()].name, policy.ellipsis_policy,
            policy.repair_mode, policy.fingerprint,
        ], name


def test_the_skill_says_what_repair_is_and_is_not():
    text = skill_text()
    lowered = text.lower()
    for stale in ("meaning-preserving", "faithful repair", "most common cause"):
        assert stale not in lowered, stale
    assert "Repair is off unless the developer turns it on" in text
    assert "Every repair needs review before it counts as evidence" in text
    assert "never calibrated" in text
    assert "Never send the developer's documents" in text
    assert "Ask before you install a package, add a dependency, or change CI" in text
    for guard in ("numeric_guard", "polarity_guard", "span_guard", "boundary_guard"):
        assert "`{}`".format(guard) in text


def test_the_skill_names_only_verdicts_tiers_and_actions_that_exist():
    from gtrex.verify import VERDICTS
    records = read(SKILL / "references" / "records-and-policies.md")
    verdicts = re.findall(r"^\| `([a-z_]+)` \| (?:contained|split|without)", records, re.M)
    assert verdicts == list(VERDICTS)
    tiers = re.findall(r"^\| `([a-z]+)` \| [a-zH].* \| (?:yes|no) \|$", records, re.M)
    ladder = DEFAULT.resolved_ladder()
    assert tiers == list(ladder.names())
    sound = re.findall(r"^\| `[a-z]+` \| .* \| (yes|no) \|$", records, re.M)
    assert sound == ["yes" if tier.sound else "no" for tier in ladder.tiers]


# --------------------------------------------------------------------------
# The scripts
# --------------------------------------------------------------------------


@pytest.mark.parametrize("script", ["gate.py", "survey.py"])
def test_scripts_use_only_the_standard_library(script):
    tree = ast.parse(read(SKILL / "scripts" / script))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            imported.add(node.module.split(".")[0])
    stdlib = getattr(sys, "stdlib_module_names", None)
    if stdlib is None:  # Python 3.9 and older have no list; this suite needs 3.10
        pytest.skip("no standard library list")
    assert imported <= set(stdlib) | {"__future__"}, imported


def write_run(folder, quotes, source="The lock opens at six. Barges wait at the lower basin.",
              policy=DEFAULT):
    profile = LadderProfile(tiers=list(policy.resolved_ladder().names()),
                            policy_fingerprint=policy.fingerprint)
    verifier = Verifier(source, policy)
    rows = []
    for number, quote in enumerate(quotes, 1):
        certificate = verifier.verify(quote)
        profile.add(certificate)
        rows.append({"id": "c{}".format(number), "claim": quote, "gtrex": certificate.as_dict()})
    manifest = Manifest(policy=policy, profile=profile, inputs={"claims": len(rows)})
    (folder / "run.json").write_text(manifest.to_json(), encoding="utf-8")
    (folder / "certified.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return folder / "run.json", folder / "certified.jsonl"


def run_gate(capsys, *argv):
    status = load_script("gate.py").main([str(argument) for argument in argv])
    captured = capsys.readouterr()
    return status, (json.loads(captured.out) if captured.out else None), captured.err


def test_gate_passes_at_and_above_the_minimum_and_fails_below(tmp_path, capsys):
    manifest, certified = write_run(
        tmp_path, ["The lock opens at six.", "Barges wait at the upper basin."])
    status, result, _ = run_gate(capsys, manifest, "--min-share", "0.5")
    assert status == 0 and result["passed"] and result["share"] == 0.5
    status, result, err = run_gate(capsys, manifest, "--min-share", "0.51",
                                   "--certified", certified)
    assert status == 1 and not result["passed"]
    assert result["not_grounded_ids"] == ["c2"] and "below the minimum" in err


def test_gate_refuses_another_policy_and_files_that_disagree(tmp_path, capsys):
    manifest, _ = write_run(tmp_path, ["The lock opens at six."], policy=PERMISSIVE)
    status, result, err = run_gate(capsys, manifest, "--min-share", "0",
                                   "--expect-policy", DEFAULT.fingerprint)
    assert status == 1 and not result["passed"] and "not the expected" in err
    other = tmp_path / "other"
    other.mkdir()
    _, two = write_run(other, ["The lock opens at six.", "Barges wait at the lower basin."],
                       policy=PERMISSIVE)
    status, result, err = run_gate(capsys, manifest, "--min-share", "0", "--certified", two)
    assert status == 1 and result["not_grounded"] == 0 and "the certified file holds 2 records" in err


def test_gate_refuses_repair_output_and_unreadable_input(tmp_path, capsys):
    manifest, _ = write_run(tmp_path, ["The lock opens at six."])
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document["repairs"] = {}
    repaired = tmp_path / "repair.json"
    repaired.write_text(json.dumps(document), encoding="utf-8")
    status, result, err = run_gate(capsys, repaired, "--min-share", "0")
    assert status == 2 and result is None and "gtrex repair" in err
    status, _, err = run_gate(capsys, tmp_path / "missing.json", "--min-share", "0")
    assert status == 2 and "cannot read" in err
    with pytest.raises(SystemExit) as stop:
        run_gate(capsys, manifest, "--min-share", "1.5")
    assert stop.value.code == 2


def test_gate_runs_on_the_output_of_gtrex_verify(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "minutes.txt").write_bytes(
        b"The board met on Monday.\r\nThe berth fee rose to 14 crowns.\r\n")
    (tmp_path / "claims.jsonl").write_text(
        json.dumps({"id": "a", "claim": "The berth fee rose to 14 crowns.",
                    "source_path": "minutes.txt"}) + "\n"
        + json.dumps({"id": "b", "claim": "The berth fee rose to 41 crowns.",
                      "source_path": "minutes.txt"}) + "\n",
        encoding="utf-8")
    assert main(["verify", "claims.jsonl", "-o", "certified.jsonl",
                 "--manifest", "run.json"]) == 0
    capsys.readouterr()
    status, result, _ = run_gate(capsys, "run.json", "--min-share", "0.5", "--certified",
                                 "certified.jsonl", "--expect-policy", DEFAULT.fingerprint)
    assert status == 0 and result["claims"] == 2 and result["not_grounded_ids"] == ["b"]


def edit_manifest(manifest, change):
    document = json.loads(manifest.read_text(encoding="utf-8"))
    change(document)
    manifest.write_text(json.dumps(document), encoding="utf-8")


def test_gate_decides_from_the_counts_and_refuses_a_changed_rate(tmp_path, capsys):
    manifest, certified = write_run(tmp_path, ["Barges wait at the upper basin."])
    status, result, _ = run_gate(capsys, manifest, "--min-share", "0.95",
                                 "--certified", certified)
    assert status == 1 and result["share"] == 0.0 and result["grounded"] == 0
    # Only the rate is changed: the counts still say that nothing verified.
    edit_manifest(manifest, lambda d: d["rates"].update(policy_accepted_rate=1.0))
    status, result, err = run_gate(capsys, manifest, "--min-share", "0.95",
                                   "--certified", certified)
    assert status == 2 and result is None
    assert "is not profile.accepted / profile.total" in err


@pytest.mark.parametrize("change, message", [
    (lambda d: d["rates"].update(policy_accepted_rate=float("nan")), "not a JSON manifest"),
    (lambda d: d["rates"].update(policy_accepted_rate=float("inf")), "not a JSON manifest"),
    (lambda d: d["rates"].update(policy_accepted_rate="1.0"), "is not a number"),
    (lambda d: d["profile"].update(accepted=2), "is larger than profile.total"),
    (lambda d: d["profile"].update(accepted=0.5), "is not a count"),
])
def test_gate_refuses_a_manifest_with_impossible_values(tmp_path, capsys, change, message):
    manifest, _ = write_run(tmp_path, ["The lock opens at six."])
    edit_manifest(manifest, change)
    status, result, err = run_gate(capsys, manifest, "--min-share", "0")
    assert status == 2 and result is None and message in err, err


def test_gate_keeps_a_quotation_with_a_line_separator_in_one_record(tmp_path, capsys):
    source = "See clause 4\u2028for details. The fee is due\x85 on demand."
    quotes = ["See clause 4\u2028for details.", "The fee is due\x85 on demand.",
              "The fee is waived."]
    manifest, certified = write_run(tmp_path, quotes, source=source)
    text = certified.read_text(encoding="utf-8")
    certified.write_text(text.replace("\\u2028", "\u2028").replace("\\u0085", "\x85"),
                         encoding="utf-8")
    assert "\u2028" in certified.read_text(encoding="utf-8")
    status, result, err = run_gate(capsys, manifest, "--min-share", "0.6",
                                   "--certified", certified)
    assert status == 0, err
    assert result["claims"] == 3 and result["not_grounded_ids"] == ["c3"]


def test_gate_reads_files_that_start_with_a_byte_order_mark(tmp_path, capsys):
    manifest, certified = write_run(
        tmp_path, ["The lock opens at six.", "Barges wait at the upper basin."])
    for path in (manifest, certified):
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    status, result, err = run_gate(capsys, manifest, "--min-share", "0.5",
                                   "--certified", certified)
    assert status == 0, err
    assert result["claims"] == 2 and result["not_grounded_ids"] == ["c2"]


@pytest.mark.parametrize("value", [None, "", 7, "E7F3CB264417247B", "e7f3cb26", "not-a-policy-id"])
def test_gate_refuses_a_manifest_without_a_policy_fingerprint(tmp_path, capsys, value):
    manifest, certified = write_run(tmp_path, ["The lock opens at six."])
    edit_manifest(manifest, lambda d: d.update(policy_fingerprint=value))
    # Without --expect-policy too: nothing else would look at the value.
    for extra in ([], ["--certified", certified], ["--expect-policy", DEFAULT.fingerprint]):
        status, result, err = run_gate(capsys, manifest, "--min-share", "1", *extra)
        assert status == 2 and result is None, extra
        assert "policy_fingerprint is not a policy fingerprint" in err


@pytest.mark.parametrize("change", [
    lambda c: c.pop("policy_fingerprint"),
    lambda c: c.update(policy_fingerprint=None),
    lambda c: c.update(policy_fingerprint="E7F3CB264417247B"),
])
def test_gate_refuses_a_certificate_without_a_policy_fingerprint(tmp_path, capsys, change):
    manifest, certified = write_run(
        tmp_path, ["The lock opens at six.", "Barges wait at the lower basin."])
    rows = [json.loads(line) for line in certified.read_text(encoding="utf-8").splitlines()]
    change(rows[1]["gtrex"])
    certified.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    status, result, err = run_gate(capsys, manifest, "--min-share", "1",
                                   "--certified", certified)
    assert status == 2 and result is None
    assert "certified.jsonl:2: the certificate has no policy fingerprint" in err


def test_gate_does_not_pass_a_bare_grounded_flag(tmp_path, capsys):
    # A manifest without a fingerprint and a certificate that is only a flag.
    manifest, certified = write_run(tmp_path, ["The lock opens at six."])
    edit_manifest(manifest, lambda d: d.update(policy_fingerprint=None))
    certified.write_text(json.dumps({"gtrex": {"grounded": True}}) + "\n", encoding="utf-8")
    status, result, _ = run_gate(capsys, manifest, "--min-share", "1",
                                 "--certified", certified)
    assert status == 2 and result is None
    # With a proper manifest the bare certificate is still refused.
    (tmp_path / "proper").mkdir()
    manifest, _ = write_run(tmp_path / "proper", ["The lock opens at six."])
    status, result, err = run_gate(capsys, manifest, "--min-share", "1",
                                   "--certified", certified)
    assert status == 2 and result is None and "no policy fingerprint" in err


def test_gate_names_the_line_in_messages_and_the_record_number_in_ids(tmp_path, capsys):
    manifest, certified = write_run(
        tmp_path, ["The lock opens at six.", "Barges wait at the upper basin.",
                   "Barges wait at the middle basin."])
    rows = [json.loads(line) for line in certified.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        del row["id"]
    lines = [json.dumps(row) for row in rows]
    # Blank lines before the second and the third record.
    certified.write_text(lines[0] + "\n\n" + lines[1] + "\n\n\n" + lines[2] + "\n",
                         encoding="utf-8")
    status, result, _ = run_gate(capsys, manifest, "--min-share", "0", "--certified", certified)
    assert status == 0 and result["not_grounded_ids"] == ["#2", "#3"]
    # A bad record is reported at its line in the file, which is line 6.
    certified.write_text(lines[0] + "\n\n" + lines[1] + "\n\n\n" + "{not json}\n",
                         encoding="utf-8")
    status, result, err = run_gate(capsys, manifest, "--min-share", "0",
                                   "--certified", certified)
    assert status == 2 and result is None
    assert "certified.jsonl:6: invalid JSON" in err
    # The skill says how each tool names a record without an id.
    text = skill_text()
    assert ("`gate.py` and the PROV export name a record that has no `id`, or the id "
            "`null`, by its record number") in text
    assert "a `gtrex` message names the record by its line in the file (`#12`)" in text
    claims = tmp_path / "claims.jsonl"
    claims.write_text("\n" + json.dumps(
        {"claim": "x", "source": "x", "gtrex": {}}) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        main(["verify", str(claims)])
    assert "claims.jsonl:2: record #2 already has a 'gtrex' field" in str(stop.value.code)


def located_run(folder, at_offsets):
    """A run on a record whose stored offsets hold other text than its quotation."""
    folder.mkdir()
    sentence = "Tickets are sold on board."
    source = "Winter: " + sentence + "\nSummer: no tickets are sold.\n"
    start = source.index("Summer")          # the quotation is elsewhere in the source
    (folder / "located.jsonl").write_text(json.dumps(
        {"id": "s1", "claim": sentence, "source": source,
         "start": start, "end": start + len(sentence)}) + "\n", encoding="utf-8")
    argv = ["verify", str(folder / "located.jsonl"), "-o", str(folder / "certified.jsonl"),
            "--manifest", str(folder / "run.json")]
    assert main(argv + (["--at-offsets"] if at_offsets else [])) == 0
    return folder / "run.json", folder / "certified.jsonl"


def test_gate_expect_scope_notices_a_run_that_lost_at_offsets(tmp_path, capsys):
    located = located_run(tmp_path / "located", at_offsets=True)
    document = located_run(tmp_path / "document", at_offsets=False)
    capsys.readouterr()
    policy = ["--expect-policy", DEFAULT.fingerprint]
    # The location check fails: the stored offsets hold other text.
    status, result, _ = run_gate(capsys, located[0], "--min-share", "1", *policy,
                                 "--certified", located[1], "--expect-scope", "span")
    assert status == 1 and result["share"] == 0.0 and result["other_scope"] == 0
    assert result["expected_scope"] == "span" and result["not_grounded_ids"] == ["s1"]
    # Without --at-offsets the same record passes under the same fingerprint ...
    status, result, _ = run_gate(capsys, document[0], "--min-share", "1", *policy,
                                 "--certified", document[1])
    assert status == 0 and result["share"] == 1.0
    assert result["policy_fingerprint"] == DEFAULT.fingerprint
    assert "expected_scope" not in result
    # ... and only the expected scope stops it.
    status, result, err = run_gate(capsys, document[0], "--min-share", "1", *policy,
                                   "--certified", document[1], "--expect-scope", "span")
    assert status == 1 and not result["passed"]
    assert result["other_scope"] == 1 and result["other_scope_ids"] == ["s1"]
    assert "1 of 1 certificates do not have the scope span" in err and "--at-offsets" in err
    # The other direction, and a certificate that names no scope.
    status, result, _ = run_gate(capsys, located[0], "--min-share", "0", "--certified",
                                 located[1], "--expect-scope", "document")
    assert status == 1 and result["other_scope_ids"] == ["s1"]
    status, result, _ = run_gate(capsys, document[0], "--min-share", "1", "--certified",
                                 document[1], "--expect-scope", "document")
    assert status == 0 and result["other_scope"] == 0
    row = json.loads(document[1].read_text(encoding="utf-8"))
    del row["gtrex"]["scope"]
    document[1].write_text(json.dumps(row) + "\n", encoding="utf-8")
    status, result, _ = run_gate(capsys, document[0], "--min-share", "1", "--certified",
                                 document[1], "--expect-scope", "document")
    assert status == 1 and result["other_scope"] == 1


def test_gate_expect_scope_needs_the_certified_file(tmp_path, capsys):
    manifest, _ = write_run(tmp_path, ["The lock opens at six."])
    with pytest.raises(SystemExit) as stop:
        run_gate(capsys, manifest, "--min-share", "1", "--expect-scope", "span")
    assert stop.value.code == 2
    assert "--expect-scope needs --certified" in capsys.readouterr().err
    gate = load_script("gate.py")
    with pytest.raises(gate.GateError):     # also when the function is called directly
        gate.gate(gate.build_parser().parse_args(
            [str(manifest), "--min-share", "1", "--expect-scope", "span"]))
    text = skill_text()
    assert "--certified ci/certified.jsonl --expect-scope span" in text
    assert "The policy fingerprint does not record the scope of the check" in text


def test_the_pytest_gate_names_its_policy_and_refuses_a_repair_manifest(tmp_path, monkeypatch):
    document = read(SKILL / "references" / "gate-and-provenance.md")
    (body,) = [body for label, _, body in fenced_blocks(document) if label == "pytest-gate"]
    # The expected fingerprint is written out, not read from the installed package.
    assert 'EXPECTED_POLICY = "{}"'.format(DEFAULT.fingerprint) in body
    assert "EXPECTED_POLICY = DEFAULT.fingerprint" not in body
    monkeypatch.chdir(tmp_path)
    space = {"__name__": "skill_example"}
    exec(compile(body, "pytest-gate", "exec"), space)
    space["check_run"]("passing.json")
    repaired = json.loads((tmp_path / "passing.json").read_text(encoding="utf-8"))
    repaired["repairs"] = {}
    (tmp_path / "repair.json").write_text(json.dumps(repaired), encoding="utf-8")
    with pytest.raises(AssertionError, match="gtrex verify"):
        space["check_run"]("repair.json")


@pytest.mark.parametrize("script", ["gate.py", "survey.py"])
def test_scripts_print_ascii_json_under_a_legacy_console_encoding(tmp_path, script):
    if script == "gate.py":
        manifest, certified = write_run(tmp_path, ["The lock opens at six.", "Barges rest."])
        rows = [json.loads(line) for line in certified.read_text(encoding="utf-8").splitlines()]
        rows[1]["id"] = "\u6f22-2"
        certified.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                     for row in rows), encoding="utf-8")
        argv = [str(manifest), "--min-share", "0.9", "--certified", str(certified)]
        expected = 1
    else:
        (tmp_path / "extract.py").write_text(
            "def ask(reply):\n    return {'value': '\u6f22', 'evidence': reply}\n",
            encoding="utf-8")
        argv = [str(tmp_path)]
        expected = 0
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    done = subprocess.run([sys.executable, str(SKILL / "scripts" / script), *argv],
                          cwd=str(tmp_path), env=env, capture_output=True)
    assert done.returncode == expected, done.stderr
    assert done.stdout.isascii() and json.loads(done.stdout)
    if script == "gate.py":
        assert json.loads(done.stdout)["not_grounded_ids"] == ["\u6f22-2"]
    else:
        assert "\u6f22" in json.loads(done.stdout)["evidence_fields"][0]["text"]


def test_what_the_skill_says_about_placeholders_and_null_quotations():
    text = skill_text()
    assert "It ends `unlocated` unless the source holds the same text" in text
    assert ("a source line `Net earnings: N/A.` grounds it, and under `DEFAULT` so does "
            "one with `n/a`") in text
    assert "the same characters" not in text
    assert Verifier("Net earnings: N/A.", DEFAULT).verify("N/A").grounded
    lower = Verifier("Net earnings: n/a.", DEFAULT).verify("N/A")
    assert lower.grounded and lower.tier == "case"
    assert Verifier("Net earnings: n/a.", STRICT).verify("N/A").verdict == "unlocated"
    assert Verifier("Net earnings were 4 crowns.", DEFAULT).verify("N/A").verdict == "unlocated"
    assert "with `claim` set to `\"\"`, which ends `degenerate`" in text
    assert Verifier("Net earnings were 4 crowns.", DEFAULT).verify("").verdict == "degenerate"
    with pytest.raises(TypeError):
        Verifier("Net earnings were 4 crowns.", DEFAULT).verify(None)


def test_what_the_skill_says_about_strict_and_letter_case():
    text = skill_text()
    assert ("| `grounded_loose` under `STRICT` | whitespace or typography differs |") in text
    assert "the `STRICT` ladder has no `case` tier" in text
    assert "case" not in STRICT.resolved_ladder().names()
    source = "The Lock opens at six.  Barges wait."
    spaced = Verifier(source, STRICT).verify("The Lock opens at six. Barges wait.")
    assert (spaced.verdict, spaced.tier) == ("grounded_loose", "whitespace")
    cased = "the lock opens at six."
    assert Verifier(source, STRICT).verify(cased).verdict == "unlocated"
    assert Verifier(source, DEFAULT).verify(cased).tier == "case"


def test_the_location_check_after_a_repair_uses_the_offsets_of_the_alignment():
    text = skill_text()
    assert ("`verify_at(repair.text, repair.alignment.start, repair.alignment.end)`, and "
            "compare them with the location the extraction stored") in text
    assert "Do not take the offsets from `repair.after`" in text
    assert "repair.after.start" not in text
    # The guide gives the same rule.
    guide = " ".join(read(ROOT / "docs" / "guide.md").split())
    assert "verifier.verify_at(repair.text, repair.alignment.start, repair.alignment.end)" in guide
    assert ("The `after` certificate of a repair comes from `verify`, so its offsets are "
            "those of the first occurrence") in guide

    # The same sentence twice: the extraction stored the second copy.
    sentence = "The berth fee rose to 14 crowns in March."
    source = "Draft: " + sentence + "\nFinal: " + sentence + "\nPilots rest on feast days."
    first = source.index(sentence)
    second = source.index(sentence, first + 1)
    stored = (second, second + len(sentence))
    verifier = Verifier(source, DEFAULT)
    repairer = gtrex.Repairer(source, Policy(repair_threshold=0.8))

    # Settled at verification: no alignment, and both certificates are document
    # checks that report the first copy.
    normalized = repairer.repair("the berth fee rose to 14 crowns in March.")
    assert normalized.action == "normalized" and normalized.alignment is None
    assert normalized.before.scope == normalized.after.scope == "document"
    assert normalized.before.start == normalized.after.start == first

    # A substitution: the aligner chose a span, here the first copy, which is
    # not the copy the extraction stored.  The comparison shows it.
    substituted = repairer.repair("The berth fee rose to 14 crowns March.")
    assert substituted.action == "substituted" and substituted.text == sentence
    chosen = (substituted.alignment.start, substituted.alignment.end)
    bound = verifier.verify_at(substituted.text, *chosen)
    assert bound.grounded and bound.scope == "span"
    assert source[bound.start:bound.end] == substituted.text
    assert chosen == (first, first + len(sentence)) and chosen != stored
    # `after` is a document check: it cannot stand in for the location check.
    assert substituted.after.scope == "document" and substituted.after.requested_span is None

    # A quotation that names the second copy: the aligner chose that copy.
    named = repairer.repair("Final: The berth fee rose to 14 crowns March.")
    assert named.action == "substituted" and named.text == "Final: " + sentence
    assert named.alignment.end == stored[1] and named.alignment.start < second
    bound = verifier.verify_at(named.text, named.alignment.start, named.alignment.end)
    assert bound.grounded and bound.scope == "span"
    assert source[bound.start:bound.end] == named.text


def test_what_the_skill_says_about_the_columns_audit_export_reads(tmp_path, capsys):
    text = skill_text()
    assert "It finds answer columns by name only" in text
    assert "it adds no answer column" in text
    assert "also when passed as `--answer-prefix Q`" in text
    assert "also when you pass `--answer-prefix Q`: a column `Q_total` is not an answer column" in text
    assert "A column whose name ends with the evidence suffix is never one" in text
    # With the prefix Q, given or not, a column needs a digit after it.
    numbered = tmp_path / "numbered.csv"
    numbered.write_text("doc,Q1,Q1_evidence,Q_total\nd1,100,,5\n", encoding="utf-8")
    for extra in ([], ["--answer-prefix", "Q"]):
        assert main(["audit-export", str(numbered), "-o", str(tmp_path / "q.json"), *extra]) == 1
        report = json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))
        assert report["answer_columns"] == ["Q1"]
    # With another prefix, every column that starts with it is an answer column.
    prefixed = tmp_path / "prefixed.csv"
    prefixed.write_text(
        "doc,ans_rent,ans_rent_evidence,ans_total,ans_total_evidence\nd1,100,x,5,y\n",
        encoding="utf-8")
    assert main(["audit-export", str(prefixed), "-o", str(tmp_path / "p.json"),
                 "--answer-prefix", "ans_"]) == 0
    report = json.loads((tmp_path / "p.json").read_text(encoding="utf-8"))
    assert report["answer_columns"] == ["ans_rent", "ans_total"]
    export = tmp_path / "export.csv"
    export.write_text("doc,rent,rent_evidence\nd1,100,\n", encoding="utf-8")
    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps({"rent": "rent_evidence"}), encoding="utf-8")
    for extra in ([], ["--evidence-map", str(mapping)]):
        # The message ends the command with exit status 1, printed on standard error.
        with pytest.raises(SystemExit) as stop:
            main(["audit-export", str(export), "-o", str(tmp_path / "a.json"), *extra])
        assert isinstance(stop.value.code, str) and "cannot audit CSV" in stop.value.code
    renamed = tmp_path / "renamed.csv"
    renamed.write_text("doc,ans_rent,ans_rent_evidence\nd1,100,\n", encoding="utf-8")
    assert main(["audit-export", str(renamed), "-o", str(tmp_path / "b.json"),
                 "--answer-prefix", "ans_"]) == 1
    report = json.loads((tmp_path / "b.json").read_text(encoding="utf-8"))
    assert report["complete"] is False
    capsys.readouterr()


def test_survey_finds_leads_and_changes_nothing(tmp_path, capsys):
    repository = tmp_path / "repo"
    (repository / "pipeline").mkdir(parents=True)
    (repository / ".github" / "workflows").mkdir(parents=True)
    (repository / "tests").mkdir()
    (repository / ".venv" / "lib").mkdir(parents=True)
    (repository / "requirements.txt").write_text("requests==2.0\n", encoding="utf-8")
    (repository / ".github" / "workflows" / "ci.yml").write_text("on: push\n", encoding="utf-8")
    (repository / "pipeline" / "extract.py").write_text(
        "import pdfplumber\n"
        "def ask(client, text):\n"
        "    reply = client.chat.completions.create(messages=[text])\n"
        "    return {'value': reply, 'evidence': reply}\n"
        "def clean_layout(raw):\n"
        "    return raw\n",
        encoding="utf-8",
    )
    (repository / ".venv" / "lib" / "skipped.py").write_text(
        "client.messages.create()\n", encoding="utf-8")
    before = {path: path.read_bytes() for path in repository.rglob("*") if path.is_file()}
    status = load_script("survey.py").main([str(repository)])
    result = json.loads(capsys.readouterr().out)
    assert status == 0
    assert after_equals(repository, before)
    assert [hit["file"] for hit in result["llm_calls"]] == ["pipeline/extract.py"]
    assert result["llm_calls"][0]["line"] == 3
    assert [hit["line"] for hit in result["evidence_fields"]] == [4]
    assert [hit["line"] for hit in result["text_conversion"]] == [1, 5]
    assert result["dependency_files"] == [{"path": "requirements.txt", "gtrex_line": None}]
    assert result["ci_files"] == [".github/workflows/ci.yml"]
    assert result["test_dirs"] == ["tests"]
    assert result["gtrex_usage"] == [] and result["llm_calls_total"] == 1


def after_equals(repository, before):
    after = {path: path.read_bytes() for path in repository.rglob("*") if path.is_file()}
    return after == before


def test_survey_reads_the_code_cells_of_a_notebook(tmp_path, capsys):
    notebook = {
        "cells": [
            {"cell_type": "markdown", "source": ["The field \"evidence\" is described here.\n"]},
            {"cell_type": "code",
             "source": ["reply = client.messages.create(messages=[text])\n",
                        "row = {\"value\": reply, \"evidence\": reply}\n"],
             "outputs": [{"output_type": "stream",
                          "text": ["{'quote': 'printed by an earlier run'}\n"]}]},
            {"cell_type": "code", "source": "span = row['span_text']"},
        ],
        "metadata": {}, "nbformat": 4, "nbformat_minor": 5,
    }
    path = tmp_path / "explore.ipynb"
    path.write_text(json.dumps(notebook, indent=1), encoding="utf-8")
    # In the file the field name is written with escaped quotation marks.
    assert '\\"evidence\\"' in path.read_text(encoding="utf-8")
    (tmp_path / "broken.ipynb").write_text(
        "{ not a notebook\nrow = {'quote': 1}\n", encoding="utf-8")
    before = {item: item.read_bytes() for item in tmp_path.iterdir()}
    assert load_script("survey.py").main([str(tmp_path)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert after_equals(tmp_path, before)
    # Code cells only: neither the markdown cell nor the stored output is a hit.
    assert result["evidence_fields"] == [
        # A file that is not a notebook is read line by line.
        {"file": "broken.ipynb", "line": 2, "text": "row = {'quote': 1}"},
        {"file": "explore.ipynb", "cell": 2, "line": 2,
         "text": 'row = {"value": reply, "evidence": reply}'},
        {"file": "explore.ipynb", "cell": 3, "line": 1, "text": "span = row['span_text']"},
    ]
    assert result["llm_calls"] == [
        {"file": "explore.ipynb", "cell": 2, "line": 1,
         "text": "reply = client.messages.create(messages=[text])"}]


def test_survey_reports_a_gtrex_requirement(tmp_path, capsys):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["gtrex==1.4.9"]\n', encoding="utf-8")
    load_script("survey.py").main([str(tmp_path)])
    result = json.loads(capsys.readouterr().out)
    assert result["dependency_files"] == [
        {"path": "pyproject.toml", "gtrex_line": 'dependencies = ["gtrex==1.4.9"]'}]


# --------------------------------------------------------------------------
# Manifests and the README
# --------------------------------------------------------------------------


def test_no_claude_plugin_marketplace_file():
    # The Claude Code plugin route was dropped; agents copy skills/gtrex instead.
    assert not (ROOT / ".claude-plugin").exists()


def test_the_extension_file_names_the_skill_and_this_release():
    document = json.loads(read(EXTENSION))
    assert document == {
        "name": "gtrex",
        "version": gtrex.__version__,
        "description": document["description"],
    }
    assert document["description"].strip()
    assert (ROOT / "skills" / document["name"] / "SKILL.md").is_file()
    assert not (ROOT / "GEMINI.md").exists()


def test_the_repository_urls_agree():
    pyproject = read(ROOT / "pyproject.toml")
    assert 'Homepage = "{}"'.format(REPOSITORY) in pyproject
    assert REPOSITORY.endswith("/" + OWNER_REPO)


def readme_section():
    text = read(ROOT / "docs" / "guide.md")
    start = text.index("\n## Use with coding agents\n")
    end = text.index("\n## ", start + 1)
    return text[start:end]


def test_the_readme_prints_the_one_line_install_first_and_the_others_after_it():
    section = readme_section()
    blocks = [body for _, language, body in fenced_blocks(section) if language == "bash"]
    assert blocks[0] == "npx skills add {}\n".format(OWNER_REPO)
    others = [line.split("#")[0].strip() for line in blocks[1].splitlines()]
    extension = json.loads(read(EXTENSION))
    skill = front_matter(read(SKILL / "SKILL.md"))[0]["name"]
    assert others == [
        "gh skill install {} {}".format(OWNER_REPO, skill),
        "gemini extensions install {}".format(REPOSITORY),
    ]
    assert extension["name"] == skill
    flat = " ".join(section.split())
    assert "`skills/gtrex`" in flat and "`~/.agents/skills/`" in flat
    assert "`~/.claude/skills/`" in flat
    assert "`gtrex=={}`".format(gtrex.__version__) in flat
    assert "not part of the installed package" in flat
    agent_lines = [body for _, language, body in fenced_blocks(section) if language == "text"]
    assert len(agent_lines) == 1
    line = agent_lines[0].strip()
    assert "{}/tree/main/skills/{}".format(REPOSITORY, skill) in line
    assert "pip install gtrex" in line
    assert line in read(ROOT / "README.md")


def test_the_changelog_entry_names_the_skill():
    changelog = read(ROOT / "CHANGELOG.md")
    entry = changelog.split("\n## ")[1]
    assert entry.startswith(gtrex.__version__)
    assert "`skills/gtrex`" in entry and "none of these files is in the wheel or the sdist" in entry


# --------------------------------------------------------------------------
# Packaging and hygiene
# --------------------------------------------------------------------------


def release_tool():
    spec = importlib.util.spec_from_file_location(
        "check_release_for_skill", ROOT / "tools" / "check_release.py")
    tool = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = tool
    try:
        spec.loader.exec_module(tool)
    finally:
        del sys.modules[spec.name]
    return tool


def test_nothing_of_the_skill_is_in_the_archives():
    tool = release_tool()
    members = set(tool.WHEEL_MEMBERS | tool.WHEEL_OPTIONAL | tool.SDIST_MEMBERS
                  | tool.SDIST_OPTIONAL)
    for member in members:
        assert "skills" not in member and "plugin" not in member, member
        assert "gemini" not in member, member
    include = re.search(r"(?ms)^\[tool\.hatch\.build\.targets\.sdist\]\ninclude = \[(.*?)\]",
                        read(ROOT / "pyproject.toml")).group(1)
    assert "skills" not in include and "plugin" not in include
    assert 'packages = ["src/gtrex"]' in read(ROOT / "pyproject.toml")


def test_the_skill_and_the_manifests_pass_the_hygiene_scan():
    tool = release_tool()
    terms = []
    source = os.environ.get(tool.TERMS_ENV, "").strip()
    if source:
        terms = tool.load_terms(source)
    for path in [*skill_files(), EXTENSION, Path(__file__)]:
        findings = tool.scan_text(name_of(path), read(path), terms)
        # A finding names the place, never the term.
        assert findings == [], [str(finding) for finding in findings]
