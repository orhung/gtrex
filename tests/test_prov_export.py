"""The PROV-JSON companion script, ``paper/prov_export.py``.

The script is not part of the installed package, so it is loaded by path.

``tests/fixtures/prov`` holds one synthetic run: ``certified.jsonl`` and
``run.json`` were written by ``gtrex verify`` (release 1.1.0, default policy)
on invented sentences, and ``run.prov.json`` was written from them by the
script as it stood in release 1.1.0. The export of valid ``gtrex verify``
output with plain record ids must not change by one byte.

``paper/example`` holds a second run on other invented sentences, made with
``gtrex verify`` of this release. Its source text and its claims are in the
folder, so the certificates are compared with what this tree gives for them,
and the export with a new export of the certificates and the manifest.
``paper/`` may hold the listed files only.

The round trip through the reference ``prov`` library is skipped when the
library is not installed. With ``GTREX_REQUIRE_PROV=1`` a missing library is
a failure instead.
"""

import copy
import dataclasses
import errno
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

import gtrex
from gtrex import DEFAULT
from gtrex.cli import main as gtrex_main
from gtrex.verify import VERDICTS

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "paper" / "prov_export.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "prov"
EXAMPLE = ROOT / "paper" / "example"


def _load_script():
    spec = importlib.util.spec_from_file_location("gtrex_paper_prov_export", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prov_export = _load_script()

# ---------------------------------------------------------------------------
# Invented sources and claims
# ---------------------------------------------------------------------------

GASKET = "The keeper replaced the worn gasket before the evening watch."
LOG = (
    "Harbour light maintenance log, station nine.\n"
    "\n"
    "The lamp was cleaned on the first day of the month. The keeper replaced the\n"
    "worn gasket before the evening watch.\n"
    "The fog signal sounded for 14 hours during the storm.\n"
    "\n"
    "The keeper replaced the worn gasket before the evening watch. Fuel use fell "
    "to 3.5 litres per night — the lowest of the season. The lens “did not "
    "crack” under the frost.\n"
)
HARVEST = (
    "Fruit growers cooperative, autumn summary.\n"
    "Pickers gathered 480 crates of pears in the second week. Rain delayed the "
    "apple harvest by three days, and the cider press stood idle until the roof "
    "was mended.\n"
)
SOURCES = {"log": LOG, "harvest": HARVEST}

#: (id, model, source, claim, expected verdict). ``None`` leaves the field out.
CLAIMS = [
    ("r01", "model-a", "log", "The lamp was cleaned on the first day of the month.",
     "grounded"),
    # Repeated: the first occurrence is broken over two lines, the second is not.
    ("r02", "model-a", "log", GASKET, "grounded"),
    ("r03", "model-b", "log",
     "The lamp was cleaned on the first day of the month. " + GASKET, "grounded"),
    ("r04", "model-b", "log", 'The lens "did not crack" under the frost.', "grounded"),
    ("r05", None, "log", "the fog signal sounded for 14 hours during the storm.",
     "grounded"),
    ("r06", "model-a", "log",
     "Fuel use fell to 3.5 litres per night, the lowest of the season.", "grounded_loose"),
    ("r07", "model-b", "log",
     "The lamp was cleaned on the first day of the month ... The fog signal sounded "
     "for 14 hours during the storm.", "stitched"),
    ("r08", "model-a", "log", "The fog signal sounded for 41 hours during the storm.",
     "unlocated"),
    ("r09", "model-b", "log", "— —", "degenerate"),
    (None, None, "harvest", "Pickers gathered 480 crates of pears in the second week.",
     "grounded"),
    ("r11", "model-b", "harvest",
     "Rain delayed the apple harvest by three days ... and the cider press was sold "
     "before the first frost of the winter.", "unlocated"),
    (12, "model-a", "harvest", "the cider press stood idle until the roof was mended.",
     "grounded"),
]


def _claim_records(claims=CLAIMS):
    records = []
    for record_id, model, source, claim, _ in claims:
        record = {"claim": claim, "source": SOURCES[source]}
        if record_id is not None:
            record["id"] = record_id
        if model is not None:
            record["model"] = model
        records.append(record)
    return records


def _write_jsonl(path, records):
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def _read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _gtrex(folder, command, records, *flags):
    """Run ``gtrex verify`` or ``gtrex repair`` on inline-source records."""
    folder.mkdir(parents=True, exist_ok=True)
    claims = _write_jsonl(folder / "claims.jsonl", records)
    certified, manifest = folder / "certified.jsonl", folder / "run.json"
    code = gtrex_main(
        [command, str(claims), "-o", str(certified), "--manifest", str(manifest), *flags]
    )
    assert code == 0
    return certified, manifest


def _export(certified, manifest, out, *flags):
    return prov_export.main([str(certified), str(manifest), "-o", str(out), *flags])


def _exported(certified, manifest, folder):
    out = folder / "out.prov.json"
    assert _export(certified, manifest, out) == 0
    return out.read_bytes()


def _no_duplicate_keys(pairs):
    keys = [key for key, _ in pairs]
    assert len(keys) == len(set(keys)), "duplicate name in the PROV-JSON document"
    return dict(pairs)


def _document(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)


def _bundle(document):
    assert len(document["bundle"]) == 1
    return next(iter(document["bundle"].values()))


def _result_names(record_id):
    return "g:span-{}".format(record_id), "g:result-{}".format(record_id)


@pytest.fixture(scope="module")
def full_run(tmp_path_factory):
    """One run of the current CLI that accepts a stitched quotation."""
    folder = tmp_path_factory.mktemp("full_run")
    policy = folder / "policy.json"
    policy.write_text(
        dataclasses.replace(DEFAULT, require_contiguous=False).to_json(), encoding="utf-8"
    )
    certified, manifest = _gtrex(
        folder, "verify", _claim_records(), "--policy-file", str(policy)
    )
    data = _exported(certified, manifest, folder)
    return {
        "certified": certified,
        "manifest": manifest,
        "records": _read_jsonl(certified),
        "data": data,
        "document": _document(data),
    }


# ---------------------------------------------------------------------------
# The mapping is unchanged
# ---------------------------------------------------------------------------


def test_the_synthetic_fixture_is_reproduced_byte_for_byte(tmp_path):
    expected = (FIXTURES / "run.prov.json").read_bytes()
    assert b"\r" not in expected
    assert _exported(FIXTURES / "certified.jsonl", FIXTURES / "run.json", tmp_path) == expected


def test_the_fixture_holds_every_verdict_and_every_tier():
    records = _read_jsonl(FIXTURES / "certified.jsonl")
    assert [record["gtrex"]["verdict"] for record in records] == [row[4] for row in CLAIMS]
    assert {record["gtrex"]["tier"] for record in records} == {
        None, "exact", "whitespace", "typography", "case", "skeleton"
    }
    assert [record.get("id") for record in records] == [row[0] for row in CLAIMS]


def test_line_ends_a_byte_order_mark_and_blank_lines_do_not_change_the_export(tmp_path):
    lines = (FIXTURES / "certified.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(CLAIMS)
    certified = tmp_path / "certified.jsonl"
    # A blank line after every record: the record without an id, the tenth,
    # is on line 19 and must still be named by its record number.
    text = "\r\n\r\n".join(lines) + "\r\n\r\n"
    certified.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    manifest = tmp_path / "run.json"
    manifest.write_bytes(
        b"\xef\xbb\xbf" + (FIXTURES / "run.json").read_bytes().replace(b"\n", b"\r\n")
    )
    assert _exported(certified, manifest, tmp_path) == (FIXTURES / "run.prov.json").read_bytes()
    # Line ends of a lone carriage return are line ends too.
    certified.write_bytes("\r".join(lines).encode("utf-8"))
    assert _exported(certified, manifest, tmp_path) == (FIXTURES / "run.prov.json").read_bytes()


def test_a_manifest_without_a_time_gives_the_run_a_fixed_name_and_no_end_time():
    records, manifest = _fixture_inputs()
    del manifest["generated_utc"]
    document = prov_export.export(records, manifest)
    # The run is named by the policy identifier and the digest of no text.
    empty = hashlib.sha256(b"").hexdigest()[:16]
    assert empty == "e3b0c44298fc1c14"
    key = "{}-{}".format(manifest["policy_fingerprint"], empty)
    assert list(document["bundle"]) == ["g:manifest-" + key]
    activity = _bundle(document)["activity"]
    assert activity["g:run-" + key] == {
        "prov:type": {"$": "g:Verification", "type": "prov:QUALIFIED_NAME"}
    }
    manifest["generated_utc"] = ""
    assert prov_export.export(records, manifest) == document


def test_a_record_without_an_id_is_named_by_its_record_number():
    bundle = _bundle(_document((FIXTURES / "run.prov.json").read_bytes()))
    assert "g:span-10" in bundle["entity"]
    assert "_:certified-10" in bundle["wasGeneratedBy"]


# ---------------------------------------------------------------------------
# What is written for each verdict
# ---------------------------------------------------------------------------


def test_the_full_run_holds_all_five_verdicts(full_run):
    verdicts = [record["gtrex"]["verdict"] for record in full_run["records"]]
    assert verdicts == [row[4] for row in CLAIMS]
    assert set(verdicts) == set(VERDICTS)
    stitched = full_run["records"][6]["gtrex"]
    assert stitched["grounded"] is True and stitched["start"] is None
    assert stitched["contiguous"] is False


def test_only_grounded_contiguous_certificates_carry_a_location_and_a_derivation(full_run):
    bundle = _bundle(full_run["document"])
    spans = 0
    for number, (record, row) in enumerate(zip(full_run["records"], CLAIMS, strict=True), 1):
        cert = record["gtrex"]
        source = SOURCES[row[2]]
        span_name, result_name = _result_names(record.get("id", number))
        quote_name = "_:quote-{}".format(record.get("id", number))
        if cert["grounded"] and cert["contiguous"]:
            spans += 1
            assert result_name not in bundle["entity"]
            entity = bundle["entity"][span_name]
            start, end = int(entity["g:start"]["$"]), int(entity["g:end"]["$"])
            assert (start, end) == (cert["start"], cert["end"])
            assert 0 <= start < end <= len(source)
            assert entity["prov:location"] == "char={},{}".format(start, end)
            assert entity["prov:value"] == source[start:end]
            assert entity["prov:type"]["$"] == "g:CertifiedSpan"
            assert entity["g:verdict"] == "grounded"
            assert entity["g:tier"] == cert["tier"]
            derivation = bundle["wasDerivedFrom"][quote_name]
            assert derivation["prov:type"] == {
                "$": "prov:Quotation", "type": "prov:QUALIFIED_NAME"
            }
            assert derivation["prov:generatedEntity"] == span_name
            used = bundle["entity"][derivation["prov:usedEntity"]]
            assert used["g:sha256"] == hashlib.sha256(source.encode("utf-8")).hexdigest()
        else:
            assert span_name not in bundle["entity"]
            entity = bundle["entity"][result_name]
            assert entity["prov:type"]["$"] == "g:Verdict"
            assert entity["g:verdict"] == cert["verdict"]
            for name in ("prov:location", "prov:value", "g:start", "g:end"):
                assert name not in entity
            assert quote_name not in bundle["wasDerivedFrom"]
        assert entity["g:policyFingerprint"] == cert["policy_fingerprint"]
    assert spans == 7 == len(bundle["wasDerivedFrom"])


def test_a_repeated_sentence_is_located_at_the_occurrence_that_was_certified(full_run):
    bundle = _bundle(full_run["document"])
    entity = bundle["entity"]["g:span-r02"]
    start, end = int(entity["g:start"]["$"]), int(entity["g:end"]["$"])
    occurrences = [
        match.start() for match in re.finditer(GASKET.replace(" ", r"\s+"), LOG)
    ]
    assert len(occurrences) == 2
    assert start == occurrences[1] > occurrences[0]
    assert LOG[start:end] == GASKET == entity["prov:value"]
    assert entity["g:tier"] == "exact"


def test_a_grounded_loose_match_is_a_result_with_its_tier_and_no_location(full_run):
    cert = full_run["records"][5]["gtrex"]
    assert cert["verdict"] == "grounded_loose" and cert["start"] is not None
    entity = _bundle(full_run["document"])["entity"]["g:result-r06"]
    assert entity == {
        "g:verdict": "grounded_loose",
        "g:policyFingerprint": cert["policy_fingerprint"],
        "g:tier": "skeleton",
        "prov:type": {"$": "g:Verdict", "type": "prov:QUALIFIED_NAME"},
    }


def test_an_accepted_stitched_quotation_keeps_its_acceptance_and_gets_no_location(full_run):
    bundle = _bundle(full_run["document"])
    cert = full_run["records"][6]["gtrex"]
    assert bundle["entity"]["g:result-r07"] == {
        "g:verdict": "stitched",
        "g:policyFingerprint": cert["policy_fingerprint"],
        "prov:type": {"$": "g:Verdict", "type": "prov:QUALIFIED_NAME"},
        "g:grounded": True,
    }
    assert "g:span-r07" not in bundle["entity"]
    assert "_:quote-r07" not in bundle["wasDerivedFrom"]
    # Only the accepted result says so; a rejected one has no such attribute.
    flagged = [name for name, entity in bundle["entity"].items() if "g:grounded" in entity]
    assert flagged == ["g:result-r07"]


def test_no_none_and_no_null_is_written(full_run):
    text = full_run["data"].decode("utf-8")
    assert "None" not in text
    assert "null" not in text

    def walk(value):
        assert value is not None
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(full_run["document"])


def test_a_stitched_quotation_the_policy_rejects_has_no_acceptance_attribute():
    bundle = _bundle(_document((FIXTURES / "run.prov.json").read_bytes()))
    assert bundle["entity"]["g:result-r07"]["g:verdict"] == "stitched"
    assert b"g:grounded" not in (FIXTURES / "run.prov.json").read_bytes()


@pytest.mark.parametrize(
    "change",
    [
        {"start": None, "end": None},
        {"start": 97, "end": 97},
        {"start": 97, "end": 46},
        {"start": -1, "end": 50},
        {"start": "46", "end": "97"},
        {"start": True, "end": 97},
        {"start": 46.0, "end": 97},
        {"contiguous": False},
        {"contiguous": 1},
        {"span_text": None},
    ],
)
def test_an_accepted_certificate_without_a_usable_span_becomes_a_result(change):
    records = _read_jsonl(FIXTURES / "certified.jsonl")[:1]
    manifest = json.loads((FIXTURES / "run.json").read_text(encoding="utf-8"))
    records[0]["gtrex"].update(change)
    bundle = _bundle(prov_export.export(records, manifest))
    assert "g:span-r01" not in bundle["entity"]
    entity = bundle["entity"]["g:result-r01"]
    assert entity["g:grounded"] is True
    assert entity["g:tier"] == "exact"
    assert "prov:location" not in entity and "g:start" not in entity
    assert bundle["wasDerivedFrom"] == {}


@pytest.mark.parametrize(
    ("verdict", "grounded", "fragment"),
    [
        ("grounded_loose", True, "'grounded' true; gtrex never accepts that verdict"),
        ("unlocated", True, "'grounded' true; gtrex never accepts that verdict"),
        ("degenerate", True, "'grounded' true; gtrex never accepts that verdict"),
        ("grounded", False, "'grounded' false; gtrex always accepts that verdict"),
    ],
)
def test_a_verdict_that_contradicts_the_acceptance_flag_is_refused(
    tmp_path, capsys, verdict, grounded, fragment
):
    # The third record is a real certified span; only the two fields change.
    records, manifest = _fixture_inputs()
    assert records[2]["gtrex"]["verdict"] == "grounded"
    records[2]["gtrex"].update(verdict=verdict, grounded=grounded)
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert 'certified.jsonl:3: certificate has the verdict "{}"'.format(verdict) in message
    assert fragment in message


def test_a_loose_match_never_becomes_a_certified_quotation():
    # The mapping itself keeps the two apart, whatever the acceptance flag says.
    cert = _fixture_inputs()[0][0]["gtrex"]
    assert prov_export._span(cert) == (cert["start"], cert["end"])
    assert prov_export._span({**cert, "verdict": "grounded_loose"}) is None


def test_a_stitched_verdict_is_exported_accepted_or_not():
    records, manifest = _fixture_inputs()
    assert records[6]["gtrex"]["verdict"] == "stitched"
    for grounded in (False, True):
        records[6]["gtrex"]["grounded"] = grounded
        entity = _bundle(prov_export.export(records, manifest))["entity"]["g:result-r07"]
        assert ("g:grounded" in entity) is grounded


def test_an_accepted_verdict_the_script_does_not_know_is_a_result_without_a_location():
    records, manifest = _fixture_inputs()
    records[0]["gtrex"]["verdict"] = "a later verdict"
    bundle = _bundle(prov_export.export(records[:1], manifest))
    assert "g:span-r01" not in bundle["entity"]
    entity = bundle["entity"]["g:result-r01"]
    assert entity["g:verdict"] == "a later verdict" and entity["g:grounded"] is True
    assert "prov:location" not in entity
    assert bundle["wasDerivedFrom"] == {}


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        (-(2 ** 31), "xsd:int"),
        (0, "xsd:int"),
        (2 ** 31 - 1, "xsd:int"),
        (2 ** 31, "xsd:integer"),
        (-(2 ** 31) - 1, "xsd:integer"),
        (10 ** 12, "xsd:integer"),
    ],
)
def test_an_integer_that_does_not_fit_32_bits_is_not_written_as_xsd_int(value, kind):
    assert prov_export.integer(value) == {"$": str(value), "type": kind}


def test_offsets_on_both_sides_of_the_32_bit_boundary():
    records, manifest = _fixture_inputs()
    records[0]["gtrex"].update(start=2 ** 31 - 1, end=2 ** 31, span_text="x")
    entity = _bundle(prov_export.export(records[:1], manifest))["entity"]["g:span-r01"]
    assert entity["g:start"] == {"$": "2147483647", "type": "xsd:int"}
    assert entity["g:end"] == {"$": "2147483648", "type": "xsd:integer"}
    assert entity["prov:location"] == "char=2147483647,2147483648"


def test_the_docstring_says_what_is_written_for_each_verdict():
    for verdict in VERDICTS:
        assert verdict in prov_export.__doc__
    for phrase in ("g:grounded", "g:recordId", "does not resolve", "gtrex repair",
                   "manifest file must travel"):
        assert phrase in prov_export.__doc__


def test_the_paper_readme_describes_the_export():
    readme = ROOT / "paper" / "README.md"
    if not readme.is_file():
        pytest.skip("paper/README.md is not in this tree")
    text = readme.read_text(encoding="utf-8")
    for verdict in VERDICTS:
        assert "`{}`".format(verdict) in text
    for phrase in ("--check", "g:grounded", "g:recordId", "gtrex repair", "pip install prov"):
        assert phrase in text


def test_the_paper_readme_states_the_conditions_the_script_applies(tmp_path):
    text = " ".join((ROOT / "paper" / "README.md").read_text(encoding="utf-8").split())
    records = _read_jsonl(FIXTURES / "certified.jsonl")
    manifest = json.loads((FIXTURES / "run.json").read_text(encoding="utf-8"))

    # An extraction activity is written for a model field that is not empty.
    assert "A record with a `model` field that is not empty also gets an extraction" in text
    for model, written in ((None, False), ("", False), (0, False), ("model-a", True)):
        record = dict(copy.deepcopy(records[0]), model=model)
        bundle = _bundle(prov_export.export([record], manifest))
        assert ("g:extraction-r01" in bundle["activity"]) == written, model

    # A record without an id is named by its number.  Records are counted
    # from 1, and a blank line is not counted.
    assert "Records are counted from 1, and blank lines are not counted." in text
    first, second = copy.deepcopy(records[0]), copy.deepcopy(records[1])
    del first["id"], second["id"]
    certified = tmp_path / "certified.jsonl"
    certified.write_text(
        "\n" + json.dumps(first) + "\n\n\n" + json.dumps(second) + "\n", encoding="utf-8"
    )
    two = copy.deepcopy(manifest)
    two["inputs"]["claims"] = 2
    two["profile"].update(total=2, accepted=sum(r["gtrex"]["grounded"] for r in (first, second)))
    run = tmp_path / "run.json"
    run.write_text(json.dumps(two), encoding="utf-8")
    names = set(_bundle(_document(_exported(certified, run, tmp_path)))["wasGeneratedBy"])
    assert {"_:certified-1", "_:certified-2"} <= names
    assert not {"_:certified-0", "_:certified-3", "_:certified-5"} & names

    # A span needs a string `span_text` of the length of its offsets as well.
    assert ("has integer offsets with `0 <= start < end` and has a string `span_text` "
            "of `end - start` characters") in text
    for span_text in (None, records[0]["gtrex"]["span_text"][1:],
                      records[0]["gtrex"]["span_text"] + " "):
        without_text = copy.deepcopy(records[0])
        without_text["gtrex"]["span_text"] = span_text
        entities = _bundle(prov_export.export([without_text], manifest))["entity"]
        assert "g:result-r01" in entities and "g:span-r01" not in entities

    # Only ASCII letters and digits stay as they are inside a name.
    assert "ASCII letters and digits, `_`, `.`, `-` and `~` stay as they are." in text
    assert prov_export.escape("Az09_.-~") == "Az09_.-~"
    assert prov_export.escape("r\u00e97") == "r%C3%A97"

    # The time must be written as a date and time with an offset that xsd allows.
    assert "or a UTC offset outside -14:00 to +14:00" in text
    odd = copy.deepcopy(manifest)
    for value in ("2026-01-31T12:00:00+14:00", "2026-01-31T12:00:00-14:00"):
        odd["generated_utc"] = value
        assert prov_export.export(records, odd)["bundle"]
    for value in ("2026-01-31T12:00:00+99:99", "2026-01-31T12:00:00+14:01",
                  "2026-01-31T12:00:00-15:00", "2026-01-31T12:00:00+05:60",
                  "2026-01-32T12:00:00+00:00"):
        odd["generated_utc"] = value
        with pytest.raises(prov_export.ExportError, match="must be a date and time"):
            prov_export.export(records, odd)

    # The profile counts are compared when the manifest holds integers.
    assert "from `profile.total` or `profile.accepted` in the manifest" in text
    assert "A profile count that is missing or is not an integer is not checked." in text

    # The count is compared only when the manifest holds an integer.
    assert "A manifest whose `inputs.claims` is missing or is not an integer is not checked;" in (
        text
    )
    for claims in ("999", None, 2.0):
        other = copy.deepcopy(two)
        other["inputs"]["claims"] = claims
        run.write_text(json.dumps(other), encoding="utf-8")
        assert _exported(certified, run, tmp_path)
    assert "used as an identifier only" in text


# ---------------------------------------------------------------------------
# The example run in paper/example, and what paper/ may hold
# ---------------------------------------------------------------------------

#: Every file below ``paper/``. The repository holds the software only, so a
#: file that is not listed here fails the suite.
PAPER_FILES = frozenset({
    "NOTES.md",
    "README.md",
    "prov_export.py",
    "example/README.md",
    "example/source.txt",
    "example/claims.jsonl",
    "example/certified.jsonl",
    "example/run.json",
    "example/run.prov.json",
})

#: The two files of the example that ``gtrex verify`` writes.  On Windows it
#: writes them with CRLF line ends; the repository stores LF.  A folder in
#: which the commands were just run again holds either.
WRITTEN_BY_GTREX = frozenset({"example/certified.jsonl", "example/run.json"})

#: (id, model, verdict, tier, start, end) of the records of the example.
EXAMPLE_RECORDS = [
    ("q1", "example-model-a", "grounded", "exact", 35, 81),
    ("q2", "example-model-a", "grounded", "whitespace", 82, 155),
    ("q3", "example-model-b", "grounded", "typography", 254, 315),
    ("q4", None, "grounded", "case", 317, 382),
    ("q5", "example-model-b", "grounded_loose", "skeleton", 157, 252),
    ("q6", "example-model-a", "stitched", None, None, None),
    ("q7", "example-model-b", "unlocated", None, None, None),
    ("q8", "example-model-a", "degenerate", None, None, None),
]
#: The number of PROV records in the export of the example.
EXAMPLE_PROV_RECORDS = 80


def _example_manifest():
    return json.loads((EXAMPLE / "run.json").read_text(encoding="utf-8"))


def _without_the_facts_of_one_run(manifest):
    """A manifest without the time, the interpreter, the system and the input path."""
    manifest = copy.deepcopy(manifest)
    del manifest["generated_utc"]
    del manifest["inputs"]["input"]
    for key in ("platform", "python", "unicode_version"):
        del manifest["tool"][key]
    return manifest


def test_the_paper_folder_holds_the_listed_files_and_nothing_else():
    paper = ROOT / "paper"
    found = {
        path.relative_to(paper).as_posix()
        for path in paper.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    assert sorted(found - PAPER_FILES) == [], "paper/ holds a file that is not listed"
    assert sorted(PAPER_FILES - found) == [], "a listed file is missing from paper/"
    for name in sorted(PAPER_FILES):
        data = (paper / name).read_bytes()
        if name in WRITTEN_BY_GTREX:
            data = data.replace(b"\r\n", b"\n")
        assert b"\r" not in data and not data.startswith(b"\xef\xbb\xbf"), name
        data.decode("utf-8")


def test_the_example_holds_every_verdict_and_a_named_model():
    records = _read_jsonl(EXAMPLE / "certified.jsonl")
    assert [
        (record["id"], record.get("model"), record["gtrex"]["verdict"],
         record["gtrex"]["tier"], record["gtrex"]["start"], record["gtrex"]["end"])
        for record in records
    ] == EXAMPLE_RECORDS
    assert {row[2] for row in EXAMPLE_RECORDS} == set(VERDICTS)
    assert {row[3] for row in EXAMPLE_RECORDS if row[2] == "grounded"} == {
        "exact", "whitespace", "typography", "case"
    }
    assert {row[1] for row in EXAMPLE_RECORDS} == {None, "example-model-a", "example-model-b"}
    # A certificate without its claim record, or the other way round, is an error.
    claims = _read_jsonl(EXAMPLE / "claims.jsonl")
    assert [{k: v for k, v in record.items() if k != "gtrex"} for record in records] == claims
    assert all(set(claim) <= {"id", "model", "claim", "source_path"} for claim in claims)
    assert {claim["source_path"] for claim in claims} == {"source.txt"}


def test_the_example_certificates_and_manifest_are_what_this_tree_gives(tmp_path):
    certified, manifest = tmp_path / "certified.jsonl", tmp_path / "run.json"
    code = gtrex_main([
        "verify", str(EXAMPLE / "claims.jsonl"), "--root", str(EXAMPLE),
        "-o", str(certified), "--manifest", str(manifest),
    ])
    assert code == 0
    committed, fresh = _read_jsonl(EXAMPLE / "certified.jsonl"), _read_jsonl(certified)
    assert len(committed) == len(fresh) == len(EXAMPLE_RECORDS)
    for old, new in zip(committed, fresh, strict=True):
        assert old["gtrex"] == new["gtrex"], old["id"]
        assert old == new, old["id"]
    # The file itself, apart from the line ends that the system of a run gives.
    assert (EXAMPLE / "certified.jsonl").read_bytes().replace(b"\r\n", b"\n") == (
        certified.read_bytes().replace(b"\r\n", b"\n")
    )

    # The certificates name the source text of the folder and its characters.
    source = (EXAMPLE / "source.txt").read_bytes()
    text = source.decode("utf-8")
    for record in committed:
        certificate = record["gtrex"]
        assert certificate["source_sha256"] == hashlib.sha256(source).hexdigest()
        assert certificate["policy_fingerprint"] == DEFAULT.fingerprint
        if certificate["start"] is not None:
            assert text[certificate["start"]:certificate["end"]] == certificate["span_text"]

    # The manifest, apart from the time, the interpreter and the system.
    stored = _example_manifest()
    assert stored["inputs"] == {"claims": 8, "documents": 1, "input": "claims.jsonl"}
    assert stored["tool"]["version"] == gtrex.__version__, (
        "paper/example was made with another release; run the commands of "
        "paper/example/README.md again"
    )
    assert stored["policy_fingerprint"] == DEFAULT.fingerprint
    assert _without_the_facts_of_one_run(stored) == _without_the_facts_of_one_run(
        json.loads(manifest.read_text(encoding="utf-8"))
    )


def _printed_commands():
    """The command lines that paper/example/README.md prints, as lists of words."""
    text = (EXAMPLE / "README.md").read_text(encoding="utf-8")
    return [
        shlex.split(line) for line in text.split("\n") if re.match(r"    (gtrex|python) ", line)
    ]


def test_the_commands_of_the_example_run_as_printed(tmp_path, monkeypatch):
    verify, export, check = _printed_commands()
    assert verify[0] == "gtrex" and export[:2] == ["python", "../prov_export.py"]
    assert check == [*export, "--check"]
    # A copy of the folder with its two inputs only, next to a copy of the script.
    work = tmp_path / "paper" / "example"
    work.mkdir(parents=True)
    for name in ("source.txt", "claims.jsonl"):
        shutil.copyfile(EXAMPLE / name, work / name)
    shutil.copyfile(SCRIPT, work.parent / "prov_export.py")
    monkeypatch.chdir(work)

    assert gtrex_main(verify[1:]) == 0
    done = subprocess.run(
        [sys.executable, *export[1:]], capture_output=True, text=True, timeout=120
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    assert sorted(path.name for path in work.iterdir()) == [
        "certified.jsonl", "claims.jsonl", "run.json", "run.prov.json", "source.txt",
    ]
    # The same certificates, and the same manifest apart from the facts of a run.
    assert _read_jsonl(work / "certified.jsonl") == _read_jsonl(EXAMPLE / "certified.jsonl")
    manifest = json.loads((work / "run.json").read_text(encoding="utf-8"))
    assert manifest["inputs"]["input"] == "claims.jsonl"
    assert _without_the_facts_of_one_run(manifest) == _without_the_facts_of_one_run(
        _example_manifest()
    )
    # An export of the same size: the time of the run is part of its names.
    bundle = _check_structure(
        _document((work / "run.prov.json").read_bytes()), len(EXAMPLE_RECORDS)
    )
    assert 1 + sum(len(part) for part in bundle.values()) == EXAMPLE_PROV_RECORDS
    # With the stored manifest in place of the new one, the printed command
    # gives the stored export byte for byte, from files with either line end.
    for line_end in (b"\n", b"\r\n"):
        for name in ("certified.jsonl", "run.json"):
            data = (EXAMPLE / name).read_bytes().replace(b"\r\n", b"\n")
            (work / name).write_bytes(data.replace(b"\n", line_end))
        again = subprocess.run([sys.executable, *export[1:]], capture_output=True, timeout=120)
        assert again.returncode == 0, again.stderr
        assert (work / "run.prov.json").read_bytes() == (EXAMPLE / "run.prov.json").read_bytes()


def test_the_check_command_of_the_example_prints_the_line_the_readme_gives(tmp_path):
    _reference_library()
    _, _, check = _printed_commands()
    text = (EXAMPLE / "README.md").read_text(encoding="utf-8")
    work = tmp_path / "paper" / "example"
    shutil.copytree(EXAMPLE, work)
    shutil.copyfile(SCRIPT, work.parent / "prov_export.py")
    done = subprocess.run(
        [sys.executable, "-X", "utf8", *check[1:]], capture_output=True, text=True,
        encoding="utf-8", cwd=work, timeout=120,
    )
    assert done.returncode == 0, done.stderr
    last = done.stdout.rstrip("\n").split("\n")[-1]
    assert "    " + last + "\n" in text
    assert last == "valid PROV-JSON: 1 bundle(s), {} records, round trip unchanged".format(
        EXAMPLE_PROV_RECORDS)


def test_the_example_run_is_reproduced_byte_for_byte(tmp_path):
    data = _exported(EXAMPLE / "certified.jsonl", EXAMPLE / "run.json", tmp_path)
    assert data == (EXAMPLE / "run.prov.json").read_bytes()
    bundle = _check_structure(_document(data), len(EXAMPLE_RECORDS))
    # One bundle and 80 records: the bundle's own entity plus what it holds.
    assert 1 + sum(len(section) for section in bundle.values()) == EXAMPLE_PROV_RECORDS
    for record_id, model, verdict, tier, start, end in EXAMPLE_RECORDS:
        span_name, result_name = _result_names(record_id)
        if verdict == "grounded":
            assert result_name not in bundle["entity"]
            entity = bundle["entity"][span_name]
            assert entity["prov:location"] == "char={},{}".format(start, end)
            assert "_:quote-" + record_id in bundle["wasDerivedFrom"]
        else:
            assert span_name not in bundle["entity"]
            entity = bundle["entity"][result_name]
            assert "prov:location" not in entity and "g:grounded" not in entity
            assert "_:quote-" + record_id not in bundle["wasDerivedFrom"]
        assert entity["g:verdict"] == verdict
        assert entity.get("g:tier") == tier
        assert ("g:extraction-" + record_id in bundle["activity"]) == (model is not None)
    assert set(bundle["agent"]) == {
        "g:gtrex-{}".format(gtrex.__version__), "g:model-example-model-a",
        "g:model-example-model-b",
    }


def test_the_documents_of_the_paper_folder_describe_the_example():
    manifest = _example_manifest()
    tool, profile = manifest["tool"], manifest["profile"]
    text = (EXAMPLE / "README.md").read_text(encoding="utf-8")
    for line in (
        "    gtrex verify claims.jsonl -o certified.jsonl --manifest run.json\n",
        "    python ../prov_export.py certified.jsonl run.json -o run.prov.json\n",
        "    python ../prov_export.py certified.jsonl run.json -o run.prov.json --check\n",
        "    valid PROV-JSON: 1 bundle(s), {} records, round trip unchanged\n".format(
            EXAMPLE_PROV_RECORDS),
        "with gtrex {} (default policy)".format(tool["version"]),
        "Python {} (Unicode {})".format(tool["python"], tool["unicode_version"]),
        "accepts {} of the {} claims".format(profile["accepted"], profile["total"]),
    ):
        assert line in text, line

    def rows(first_cell):
        return [
            [cell.strip().replace("`", "") for cell in line.strip("|").split("|")]
            for line in text.split("\n") if re.match(first_cell, line)
        ]

    # The table of files names every file of the folder but the document itself.
    assert {"example/" + row[0] for row in rows(r"\| `[a-z.]+\.[a-z]+` \|")} == {
        name for name in PAPER_FILES if name.startswith("example/")
    } - {"example/README.md"}
    # The table of records is the content of the certificates.
    table = rows(r"\| `q\d` \|")
    for row, (record_id, model, verdict, tier, start, end) in zip(
        table, EXAMPLE_RECORDS, strict=True
    ):
        assert row[:4] == [record_id, model or "none", verdict, tier or "none"]
        if start is None:
            assert row[4] == "none"
        elif verdict == "grounded":
            assert row[4] == "{} to {}".format(start, end)
        else:
            assert row[4] == "{} to {}, not accepted".format(start, end)
        name, _, rest = row[5].partition(", ")
        assert name == ("g:span-" if verdict == "grounded" else "g:result-") + record_id
        assert rest == ("with location and derivation" if verdict == "grounded"
                        else "no location")

    # paper/README.md lists what the folder holds, and both documents name
    # the release and the size of the example.
    readme = (ROOT / "paper" / "README.md").read_text(encoding="utf-8")
    listing = readme.split("\n## What is here\n")[1].split("\n## ")[0]
    listed = re.findall(r"^\| `([^`]+)` \|", listing, flags=re.MULTILINE)
    assert sorted(listed) == sorted(
        {name if "/" not in name else name.split("/")[0] + "/" for name in PAPER_FILES}
        - {"README.md"}
    )
    notes = " ".join((ROOT / "paper" / "NOTES.md").read_text(encoding="utf-8").split())
    made_with = "made with gtrex {}".format(tool["version"])
    assert made_with in " ".join(readme.split()) and made_with in notes
    assert "The example contains one bundle and {} records.".format(
        EXAMPLE_PROV_RECORDS) in notes
    for stale in ("replay_corpus_b", "results/", "corpus-b-", "corpus-a-"):
        assert stale not in readme and stale not in notes and stale not in text, stale
    # The text of the example is described as what it is.
    flat = " ".join(text.split())
    assert "They are not the output of an extraction run" in flat
    assert "written by hand" not in flat and "No model produced" not in flat
    assert "This repository stores them with LF, and the tests accept both." in flat
    # The command of the notes names its folder and writes into the example.
    assert (
        "run this from the repository root: ```bash python paper/prov_export.py "
        "paper/example/certified.jsonl paper/example/run.json -o "
        "paper/example/run.prov.json ```"
    ) in notes


def test_the_notes_give_procedure_and_no_result_of_the_study():
    raw = (ROOT / "paper" / "NOTES.md").read_text(encoding="utf-8")
    notes = " ".join(raw.split())
    readme = " ".join((ROOT / "paper" / "README.md").read_text(encoding="utf-8").split())
    assert (
        "The folder holds no script and no record of the study, and no table of its "
        "results. `NOTES.md` gives procedure. The few results that it names are printed in "
        "the paper; its sampling parameters (pool sizes, years, length limits) are given "
        "only in `NOTES.md`."
    ) in readme
    assert "The results are in the paper and are not repeated here." in notes
    # No table of results and no rate: the notes hold no Markdown table and
    # no percentage.
    assert not [line for line in raw.split("\n") if line.startswith("|")]
    assert "%" not in raw
    # No count of four digits or more, apart from the three limits of the
    # sampling rules.  Every result count of the study that the notes held
    # was of that size or a percentage.
    assert sorted(set(re.findall(r"\b\d{1,3}(?:,\d{3})+\b", raw))) == ["12,000", "8,000", "96,000"]
    # Outside code, the only runs of four digits are years.
    assert sorted(set(re.findall(r"(?<![\d,.])\d{4,}", re.sub(r"`[^`]*`", "", raw)))) == [
        "2000", "2004", "2016", "2021", "2026",
    ]
    # What the review found in the notes and the paper does not print.
    for gone in (
        "pre-release build", "1.0.0", "Seed `", "ledger", "pilot", "Windows 11",
        "working set", "autojunk=True", "MATCH_LESSER", "quartiles",
        "38 records", "hard-wrapped", "its own HTML-to-text parser", "invalid-JSON",
    ):
        assert gone not in notes, gone
    # The sections that remain, in order.
    assert re.findall(r"(?m)^## (.+)$", raw) == [
        "Software and runtime", "Corpus A", "Corpus B", "Baseline (Section V-C)",
        "LangExtract audit (Section V-D)", "Planted edits (Sections V-D and V-E)",
        "Guarded repair (Sections III-D and V-E)", "Timings (Section V-F)",
        "PROV export (Section III-C)",
    ]
    # The limits of the span guard, as the code has them.
    assert (
        "alignment coverage of at least {} and limits the projected source span to {} times"
        .format(DEFAULT.min_repair_coverage, DEFAULT.max_source_expansion)
    ) in notes


# ---------------------------------------------------------------------------
# Structure, checked without the reference library
# ---------------------------------------------------------------------------


def _check_structure(document, record_count):
    assert set(document) == {"prefix", "entity", "bundle"}
    assert set(document["prefix"]) == {"g"}
    # One bundle per run, declared as an entity of the document.
    assert len(document["bundle"]) == 1
    assert list(document["entity"]) == list(document["bundle"])
    bundle_name = next(iter(document["bundle"]))
    assert document["entity"][bundle_name]["prov:type"]["$"] == "prov:Bundle"
    bundle = document["bundle"][bundle_name]
    assert set(bundle) == {
        "entity", "activity", "agent", "used", "wasGeneratedBy", "wasAssociatedWith",
        "wasDerivedFrom",
    }
    entity, activity, agent = bundle["entity"], bundle["activity"], bundle["agent"]

    # All names are unique, inside a section and across sections.
    declared = [*entity, *activity, *agent, bundle_name]
    assert len(declared) == len(set(declared))
    relations = [
        name
        for section in ("used", "wasGeneratedBy", "wasAssociatedWith", "wasDerivedFrom")
        for name in bundle[section]
    ]
    assert len(relations) == len(set(relations))
    assert not set(relations) & set(declared)
    for name in declared:
        assert name.startswith("g:")
    for name in relations:
        assert name.startswith("_:")

    # Every relation points to something that is declared, of the right kind.
    for relation in bundle["used"].values():
        assert set(relation) == {"prov:activity", "prov:entity"}
        assert relation["prov:activity"] in activity
        assert relation["prov:entity"] in entity
    for relation in bundle["wasGeneratedBy"].values():
        assert set(relation) == {"prov:activity", "prov:entity"}
        assert relation["prov:activity"] in activity
        assert relation["prov:entity"] in entity
    for relation in bundle["wasDerivedFrom"].values():
        assert relation["prov:generatedEntity"] in entity
        assert relation["prov:usedEntity"] in entity
        assert relation["prov:activity"] in activity
    for relation in bundle["wasAssociatedWith"].values():
        assert relation["prov:activity"] in activity
        assert relation["prov:agent"] in agent
        assert agent[relation["prov:agent"]]["prov:type"]["$"] == "prov:SoftwareAgent"

    # The plan is associated with the run, and with nothing else.
    runs = [name for name, item in activity.items()
            if item["prov:type"]["$"] == "g:Verification"]
    assert len(runs) == 1
    planned = [item for item in bundle["wasAssociatedWith"].values() if "prov:plan" in item]
    assert len(planned) == 1
    assert planned[0]["prov:activity"] == runs[0]
    assert entity[planned[0]["prov:plan"]]["prov:type"]["$"] == "prov:Plan"
    assert bundle["wasAssociatedWith"]["_:assoc-run"] is planned[0]

    # Every record has exactly one result, generated by the run.
    results = [name for name, item in entity.items()
               if item["prov:type"]["$"] in ("g:CertifiedSpan", "g:Verdict")]
    assert len(results) == record_count
    certified = [item for name, item in bundle["wasGeneratedBy"].items()
                 if name.startswith("_:certified-")]
    assert sorted(item["prov:entity"] for item in certified) == sorted(results)
    assert {item["prov:activity"] for item in certified} == {runs[0]}

    # Every qualified name uses a declared or a standard prefix.
    def prefixes(value):
        if isinstance(value, dict):
            if value.get("type") == "prov:QUALIFIED_NAME":
                yield value["$"].split(":", 1)[0]
            for key, item in value.items():
                if ":" in key:
                    yield key.split(":", 1)[0]
                yield from prefixes(item)

    assert set(prefixes(document)) <= {"g", "prov", "_"}
    return bundle


def test_the_structure_of_the_fixture_export():
    document = _document((FIXTURES / "run.prov.json").read_bytes())
    bundle = _check_structure(document, len(CLAIMS))
    assert len(bundle["entity"]) == 1 + 2 + 12 + 12
    assert set(bundle["agent"]) == {"g:gtrex-1.1.0", "g:model-model-a", "g:model-model-b"}


def test_the_structure_of_the_full_run(full_run):
    bundle = _check_structure(full_run["document"], len(CLAIMS))
    manifest = json.loads(full_run["manifest"].read_text(encoding="utf-8"))
    assert manifest["tool"]["version"] == gtrex.__version__
    assert "g:gtrex-{}".format(gtrex.__version__) in bundle["agent"]
    plan = bundle["entity"]["g:policy-{}".format(manifest["policy_fingerprint"])]
    assert plan["g:fingerprint"] == manifest["policy_fingerprint"]
    assert plan["g:acceptThrough"] == "case"
    assert plan["g:verifierRevision"] == {"$": "7", "type": "xsd:int"}
    # Records with a model have an extraction; the two without one do not.
    extractions = [name for name in bundle["activity"] if name.startswith("g:extraction-")]
    assert len(extractions) == sum(1 for row in CLAIMS if row[1] is not None) == 10


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

AWKWARD_IDS = ["q 1", "q%201", "a/b:c", "café"]
AWKWARD_NAMES = ["q%201", "q%25201", "a%2Fb%3Ac", "caf%C3%A9"]


@pytest.fixture(scope="module")
def awkward_run(tmp_path_factory):
    folder = tmp_path_factory.mktemp("awkward")
    records = [
        {"id": record_id, "model": model, "source": HARVEST,
         "claim": "Pickers gathered 480 crates of pears in the second week."}
        for record_id, model in zip(
            AWKWARD_IDS, ["lab/model v2", "lab/model v2", "model-a", "modèle"],
            strict=True,
        )
    ]
    records.append({"id": "plain-1", "model": "model-a", "source": HARVEST,
                    "claim": "Rain delayed the apple harvest by three weeks."})
    # An awkward id on a quotation that is rejected: a result, not a span.
    records.append({"id": "r 9", "model": "model-a", "source": HARVEST,
                    "claim": "Pickers gathered 840 crates of plums in the second week."})
    certified, manifest = _gtrex(folder, "verify", records)
    data = _exported(certified, manifest, folder)
    return {"certified": certified, "manifest": manifest, "data": data,
            "document": _document(data)}


def test_an_awkward_id_on_a_rejected_quotation_is_escaped_and_kept(awkward_run):
    bundle = _bundle(awkward_run["document"])
    assert "g:result-r 9" not in bundle["entity"]
    entity = bundle["entity"]["g:result-r%209"]
    assert entity["g:verdict"] == "unlocated"
    assert entity["g:recordId"] == "r 9"
    assert list(entity)[-1] == "g:recordId"
    assert bundle["wasGeneratedBy"]["_:certified-r%209"]["prov:entity"] == "g:result-r%209"


def test_awkward_ids_get_different_names_and_keep_the_raw_id(awkward_run):
    bundle = _check_structure(awkward_run["document"], 6)
    assert prov_export.escape("q 1") == "q%201"
    assert len(set(AWKWARD_NAMES)) == 4
    for raw, name in zip(AWKWARD_IDS, AWKWARD_NAMES, strict=True):
        assert prov_export.escape(raw) == name
        entity = bundle["entity"]["g:span-" + name]
        assert entity["g:recordId"] == raw
        assert list(entity)[-1] == "g:recordId"
        for section, prefix in (
            ("used", "_:used-source-"), ("used", "_:used-claim-"), ("used", "_:read-"),
            ("wasGeneratedBy", "_:quoted-"), ("wasGeneratedBy", "_:certified-"),
            ("wasAssociatedWith", "_:assoc-"), ("wasDerivedFrom", "_:quote-"),
        ):
            assert prefix + name in bundle[section]
        assert "g:extraction-" + name in bundle["activity"]
    # A plain id is written as it is, on a result as on a span.
    assert "g:recordId" not in bundle["entity"]["g:result-plain-1"]
    assert sum("g:recordId" in entity for entity in bundle["entity"].values()) == 5


def test_awkward_model_names_are_escaped_and_keep_the_raw_name(awkward_run):
    agents = _bundle(awkward_run["document"])["agent"]
    assert agents["g:model-lab%2Fmodel%20v2"]["g:name"] == "lab/model v2"
    assert agents["g:model-mod%C3%A8le"]["g:name"] == "modèle"
    assert "g:name" not in agents["g:model-model-a"]
    assert len(agents) == 4


def test_plain_ids_and_plain_model_names_add_no_attribute(full_run):
    for data in (full_run["data"], (FIXTURES / "run.prov.json").read_bytes()):
        assert b"g:recordId" not in data
        assert b"g:name" not in data


def test_the_escape_is_the_identity_on_plain_names_and_never_collides():
    plain = "ABCxyz_0189.-~"
    assert prov_export.escape(plain) == plain
    assert prov_export.escape(12) == "12"
    values = ["a b", "a%20b", "a%2520b", "a+b", "a/b", "a:b", "a\nb", "é", "%C3%A9"]
    assert len({prov_export.escape(value) for value in values}) == len(values)
    for value in values:
        assert re.fullmatch(r"[A-Za-z0-9_.~%-]+", prov_export.escape(value))


def test_a_null_id_is_no_id_and_the_word_none_stays_out_of_the_names(tmp_path):
    records, manifest = _fixture_inputs()
    records[0]["id"] = None
    records[3]["id"] = None
    certified = _write_jsonl(tmp_path / "certified.jsonl", records)
    assert '"id": null' in certified.read_text(encoding="utf-8")
    data = _exported(certified, FIXTURES / "run.json", tmp_path)
    assert b"None" not in data and b"null" not in data
    bundle = _check_structure(_document(data), len(CLAIMS))
    # Named by the record number, like the tenth record, which has no id at all.
    for name in ("g:span-1", "g:span-4", "g:span-10"):
        assert name in bundle["entity"]
        assert "g:recordId" not in bundle["entity"][name]
    assert "g:extraction-1" in bundle["activity"]
    # A real id that reads "None" is text like any other.
    records[0]["id"] = "None"
    assert "g:span-None" in _bundle(prov_export.export(records, manifest))["entity"]


def test_values_from_the_manifest_and_the_digest_are_escaped_inside_names():
    records, manifest = _fixture_inputs()
    manifest["policy_fingerprint"] = "a b"
    manifest["tool"]["version"] = "1.4.9 dev/x"
    for record in records:
        record["gtrex"]["policy_fingerprint"] = "a b"
        if record["gtrex"]["source_sha256"].startswith("e9e9"):
            record["gtrex"]["source_sha256"] = "not a digest/at all"
    document = prov_export.export(records, manifest)
    bundle = _check_structure(document, len(CLAIMS))
    names = [*document["bundle"], *bundle["entity"], *bundle["activity"], *bundle["agent"]]
    assert all(re.fullmatch(r"g:[A-Za-z0-9_.~%+!-]+", name) for name in names)
    key = "a%20b-" + hashlib.sha256(manifest["generated_utc"].encode("utf-8")).hexdigest()[:16]
    assert list(document["bundle"]) == ["g:manifest-" + key]
    assert "g:run-" + key in bundle["activity"]
    # The raw values stay in the attributes.
    assert bundle["entity"]["g:policy-a%20b"]["g:fingerprint"] == "a b"
    assert bundle["agent"]["g:gtrex-1.4.9%20dev%2Fx"]["g:version"] == "1.4.9 dev/x"
    assert bundle["entity"]["g:source-not%20a%20digest%2Fat%20"]["g:sha256"] == (
        "not a digest/at all"
    )


def test_a_version_with_a_local_label_keeps_its_name():
    records, manifest = _fixture_inputs()
    manifest["tool"]["version"] = "1!2.0+local.1"
    agents = _bundle(prov_export.export(records, manifest))["agent"]
    assert agents["g:gtrex-1!2.0+local.1"]["g:version"] == "1!2.0+local.1"


def test_the_id_run_keeps_the_plan_and_gets_its_own_association():
    records, manifest = _fixture_inputs()
    records[0]["id"] = "run"
    assert records[0]["model"] == "model-a"
    document = prov_export.export(records, manifest)
    bundle = _check_structure(document, len(CLAIMS))
    associated = bundle["wasAssociatedWith"]
    # The run's own association keeps its name, its agent and the plan.
    run = associated["_:assoc-run"]
    assert bundle["activity"][run["prov:activity"]]["prov:type"]["$"] == "g:Verification"
    assert run["prov:agent"] == "g:gtrex-1.1.0"
    assert run["prov:plan"] == "g:policy-" + manifest["policy_fingerprint"]
    # The extraction of the record is associated with its model under another name.
    assert associated["_:model-assoc-run"] == {
        "prov:activity": "g:extraction-run", "prov:agent": "g:model-model-a"
    }
    assert "g:span-run" in bundle["entity"]
    # No other id is named this way, and no record id can produce that name.
    assert [name for name in associated if name.startswith("_:model-")] == ["_:model-assoc-run"]
    assert "_:assoc-r02" in associated
    # Without a model there is no second association at all.
    del records[0]["model"]
    associated = _bundle(prov_export.export(records, manifest))["wasAssociatedWith"]
    assert "_:model-assoc-run" not in associated and "prov:plan" in associated["_:assoc-run"]


def test_records_may_come_from_any_iterable():
    records, manifest = _fixture_inputs()
    expected = prov_export.export(records, manifest)
    assert prov_export.export(iter(records), manifest) == expected
    assert prov_export.export((record for record in records), manifest) == expected
    assert prov_export.export(iter(records), manifest, lines=range(1, 13)) == expected
    # With line numbers of its own, the caller must give one for every record.
    with pytest.raises(ValueError):
        prov_export.export(records, manifest, lines=[1, 2, 3])


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

KEEP = b"an earlier export\n"


def _fixture_inputs():
    records = _read_jsonl(FIXTURES / "certified.jsonl")
    manifest = json.loads((FIXTURES / "run.json").read_text(encoding="utf-8"))
    return records, manifest


def _refused(tmp_path, capsys, certified, manifest, *flags):
    """Run the export over an existing output and return the one-line message."""
    out = tmp_path / "out.prov.json"
    out.write_bytes(KEEP)
    before = sorted(path.name for path in tmp_path.iterdir())
    capsys.readouterr()
    assert _export(certified, manifest, out, *flags) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("prov_export: ")
    assert captured.err.endswith("\n") and captured.err.count("\n") == 1
    assert out.read_bytes() == KEEP
    assert sorted(path.name for path in tmp_path.iterdir()) == before
    return captured.err


def _refused_inputs(tmp_path, capsys, records, manifest):
    certified = _write_jsonl(tmp_path / "certified.jsonl", records)
    manifest_path = tmp_path / "run.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return _refused(tmp_path, capsys, certified, manifest_path)


def test_duplicate_record_ids_are_refused_with_both_line_numbers(tmp_path, capsys):
    records, manifest = _fixture_inputs()
    records[3]["id"] = "r02"
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:4: " in message
    assert 'record id "r02" is already used by line 2' in message


def test_a_missing_id_that_collides_with_a_numeric_id_is_refused(tmp_path, capsys):
    records, manifest = _fixture_inputs()
    records[0]["id"] = 2
    del records[1]["id"]
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:2: " in message
    assert 'record id "2" is already used by line 1' in message
    assert "has no 'id'" in message


def test_duplicate_ids_are_reported_by_line_even_after_a_blank_line(tmp_path, capsys):
    records, _ = _fixture_inputs()
    first, second = json.dumps(records[0]), json.dumps(records[0])
    certified = tmp_path / "certified.jsonl"
    certified.write_text(first + "\n\n\n" + second + "\n", encoding="utf-8")
    message = _refused(tmp_path, capsys, certified, FIXTURES / "run.json")
    assert "certified.jsonl:4: " in message and "used by line 1" in message


def test_mixed_policy_identifiers_are_refused_with_both_identifiers(tmp_path, capsys):
    records, manifest = _fixture_inputs()
    records[4]["gtrex"]["policy_fingerprint"] = "0123456789abcdef"
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:5: " in message
    assert "policy 0123456789abcdef" in message
    assert "policy {}".format(manifest["policy_fingerprint"]) in message


def test_repair_output_is_refused_and_named(tmp_path, capsys):
    certified, manifest = _gtrex(
        tmp_path / "repair", "repair", _claim_records(), "--threshold", "0.65"
    )
    first = _read_jsonl(certified)[0]["gtrex"]
    assert "action" in first and "before" in first
    message = _refused(tmp_path, capsys, certified, manifest)
    assert "certified.jsonl:1: " in message
    assert "`gtrex repair` output" in message
    assert "exports `gtrex verify` certificates" in message


def test_a_repair_manifest_is_refused_with_the_certificates_of_a_verify_run(
    tmp_path, capsys
):
    # Under one policy the two runs count the same claims and the same accepted
    # quotations, so only the 'repairs' field tells the manifests apart.
    certified, verify_manifest = _gtrex(tmp_path / "verify", "verify", _claim_records())
    _, repair_manifest = _gtrex(tmp_path / "repair", "repair", _claim_records())
    verified = json.loads(verify_manifest.read_text(encoding="utf-8"))
    repaired = json.loads(repair_manifest.read_text(encoding="utf-8"))
    assert "repairs" in repaired and "repairs" not in verified
    assert repaired["policy_fingerprint"] == verified["policy_fingerprint"]
    assert repaired["profile"] == verified["profile"]
    assert repaired["inputs"]["claims"] == verified["inputs"]["claims"]
    capsys.readouterr()
    message = _refused(tmp_path, capsys, certified, repair_manifest)
    assert "run.json: this is the manifest of a `gtrex repair` run" in message
    assert "`gtrex verify` run" in message
    with pytest.raises(prov_export.ExportError):
        prov_export.export(_read_jsonl(certified), repaired)
    assert _export(certified, verify_manifest, tmp_path / "ok.prov.json") == 0


def test_a_record_without_a_certificate_is_refused(tmp_path, capsys):
    records, manifest = _fixture_inputs()
    del records[2]["gtrex"]
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:3: " in message
    assert "no 'gtrex' object" in message and "`gtrex verify -o`" in message


@pytest.mark.parametrize(
    ("record", "fragment"),
    [
        (["not", "an", "object"], "expected a JSON object"),
        ({"gtrex": {}}, "no string 'claim'"),
        ({"claim": 7, "gtrex": {}}, "no string 'claim'"),
        ({"claim": "A sentence.", "gtrex": "grounded"}, "no 'gtrex' object"),
    ],
)
def test_a_record_of_the_wrong_shape_is_refused(tmp_path, capsys, record, fragment):
    records, manifest = _fixture_inputs()
    records[5] = record
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:6: " in message and fragment in message


@pytest.mark.parametrize(
    "key", ["verdict", "grounded", "policy_fingerprint", "source_sha256"]
)
def test_a_certificate_without_a_required_field_is_refused(tmp_path, capsys, key):
    records, manifest = _fixture_inputs()
    del records[6]["gtrex"][key]
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:7: certificate has no '{}'".format(key) in message


@pytest.mark.parametrize(
    ("key", "value"),
    [("verdict", None), ("grounded", "yes"), ("grounded", 1), ("source_sha256", 5)],
)
def test_a_certificate_field_of_the_wrong_type_is_refused(tmp_path, capsys, key, value):
    records, manifest = _fixture_inputs()
    records[0]["gtrex"][key] = value
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:1: certificate '{}' must be".format(key) in message


@pytest.mark.parametrize("key", ["tool", "policy", "policy_fingerprint", "schema"])
def test_a_manifest_without_a_required_field_is_refused(tmp_path, capsys, key):
    records, manifest = _fixture_inputs()
    del manifest[key]
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "run.json: no '{}'".format(key) in message
    assert "`gtrex verify --manifest`" in message


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (lambda m: m["tool"].pop("version"), "'tool' has no 'version'"),
        (lambda m: m["tool"].update(verifier_revision="7"), "must be an integer"),
        (lambda m: m["policy"].pop("accept_through"), "'accept_through'"),
        (lambda m: m.update(policy="default"), "'accept_through'"),
        (lambda m: m.update(tool=[]), "'tool' must be an object"),
        (lambda m: m.update(generated_utc=5), "'generated_utc' must be a string"),
    ],
)
def test_a_manifest_of_the_wrong_shape_is_refused(tmp_path, capsys, change, fragment):
    records, manifest = _fixture_inputs()
    change(manifest)
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "run.json: " in message and fragment in message


def test_a_manifest_that_is_not_an_object_is_refused(tmp_path, capsys):
    records, _ = _fixture_inputs()
    message = _refused_inputs(tmp_path, capsys, records, ["gtrex/manifest/1"])
    assert "run.json: expected a JSON object" in message


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (lambda m: m["tool"].update(version=None), "'tool.version' must be a string"),
        (lambda m: m["tool"].update(version={"major": 1}), "'tool.version' must be a string"),
        (lambda m: m["tool"].update(python=3.14), "'tool.python' must be a string"),
        (lambda m: m["tool"].update(unicode_version=16),
         "'tool.unicode_version' must be a string"),
        (lambda m: m["policy"].update(accept_through=None),
         "'policy.accept_through' must be a string"),
        (lambda m: m.update(generated_utc="yesterday"), "must be a date and time"),
        (lambda m: m.update(generated_utc="2026-02-30T10:00:00+00:00"),
         "must be a date and time"),
        (lambda m: m.update(generated_utc="2026-11-27 15:09:48"), "must be a date and time"),
        (lambda m: m.update(generated_utc="2026-11-27T15:09:48+00:00 or so"),
         "must be a date and time"),
    ],
)
def test_a_manifest_value_that_would_not_be_valid_in_the_export_is_refused(
    tmp_path, capsys, change, fragment
):
    records, manifest = _fixture_inputs()
    change(manifest)
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "run.json: " in message and fragment in message


@pytest.mark.parametrize(
    "generated",
    [
        "2026-11-27T15:09:48+00:00",
        "2026-11-27T15:09:48Z",
        "2026-11-27T15:09:48",
        "2026-11-27T15:09:48.250-05:30",
    ],
)
def test_the_forms_of_a_date_and_time_are_accepted(generated):
    records, manifest = _fixture_inputs()
    manifest["generated_utc"] = generated
    (run,) = (
        item for item in _bundle(prov_export.export(records, manifest))["activity"].values()
        if item["prov:type"]["$"] == "g:Verification"
    )
    assert run["prov:endTime"] == generated


@pytest.mark.parametrize("line", ['"tier": NaN', '"tier": {"name": "exact"}', '"tier": 1'])
def test_a_tier_that_is_not_text_is_refused(tmp_path, capsys, line):
    lines = (FIXTURES / "certified.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines[1].count('"tier": "exact"') == 1
    lines[1] = lines[1].replace('"tier": "exact"', line)
    certified = tmp_path / "certified.jsonl"
    certified.write_text("\n".join(lines) + "\n", encoding="utf-8")
    message = _refused(tmp_path, capsys, certified, FIXTURES / "run.json")
    assert "certified.jsonl:2: certificate 'tier' must be a string or null" in message


def test_two_source_digests_with_the_same_first_characters_are_refused(tmp_path, capsys):
    records, manifest = _fixture_inputs()
    first = records[0]["gtrex"]["source_sha256"]
    other = first[:16] + "0" * 48
    assert records[1]["gtrex"]["source_sha256"] == first != other
    records[1]["gtrex"]["source_sha256"] = other
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:2: source digest" in message
    assert '"{}"'.format(other) in message and '"{}"'.format(first) in message
    assert "of line 1" in message and "same 16 characters" in message


def test_two_quotations_whose_digests_share_a_name_are_refused(tmp_path, capsys, monkeypatch):
    records, manifest = _fixture_inputs()
    real = prov_export.sha256

    def colliding(text):
        # Every quotation gets the same first 16 characters and its own rest.
        return "0123456789abcdef" + real(text)[16:]

    monkeypatch.setattr(prov_export, "sha256", colliding)
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:2: quotation with the digest" in message
    assert "of line 1" in message
    # The same quotation twice is one entity, not a collision.
    records[1]["claim"] = records[0]["claim"]
    bundle = _bundle(prov_export.export(records[:2], manifest))
    assert list(name for name in bundle["entity"] if name.startswith("g:claim-")) == [
        "g:claim-0123456789abcdef"
    ]


@pytest.mark.parametrize("kept", [0, 1, 5, 11])
def test_a_certificate_file_that_is_not_the_whole_run_is_refused(tmp_path, capsys, kept):
    records, manifest = _fixture_inputs()
    assert manifest["inputs"]["claims"] == len(records) == 12
    message = _refused_inputs(tmp_path, capsys, records[:kept], manifest)
    assert "certified.jsonl: holds {} record(s)".format(kept) in message
    assert "the manifest counts 12 claim(s)" in message
    assert "incomplete or belongs to another run" in message


def test_more_certificates_than_the_manifest_counts_are_refused(tmp_path, capsys):
    records, manifest = _fixture_inputs()
    extra = copy.deepcopy(records[0])
    extra["id"] = "r13"
    message = _refused_inputs(tmp_path, capsys, [*records, extra], manifest)
    assert "holds 13 record(s), but the manifest counts 12 claim(s)" in message


def test_a_run_of_no_claims_is_exported(tmp_path):
    _, manifest = _fixture_inputs()
    manifest["inputs"]["claims"] = 0
    manifest["profile"].update(total=0, accepted=0)
    certified = tmp_path / "certified.jsonl"
    certified.write_bytes(b"")
    manifest_path = tmp_path / "run.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    bundle = _bundle(_document(_exported(certified, manifest_path, tmp_path)))
    # The plan, the run and gtrex, and the one association between them.
    assert list(bundle["entity"]) == ["g:policy-" + manifest["policy_fingerprint"]]
    assert len(bundle["activity"]) == len(bundle["agent"]) == 1
    assert list(bundle["wasAssociatedWith"]) == ["_:assoc-run"]
    assert bundle["used"] == bundle["wasGeneratedBy"] == bundle["wasDerivedFrom"] == {}


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.pop("inputs"),
        lambda m: m["inputs"].pop("claims"),
        lambda m: m.update(inputs="claims.jsonl"),
        lambda m: m["inputs"].update(claims="12"),
        lambda m: m["inputs"].update(claims=True),
    ],
)
def test_a_manifest_without_a_claim_count_is_not_checked_for_completeness(tmp_path, change):
    records, manifest = _fixture_inputs()
    change(manifest)
    del manifest["profile"]
    certified = _write_jsonl(tmp_path / "certified.jsonl", records[:2])
    manifest_path = tmp_path / "run.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _check_structure(_document(_exported(certified, manifest_path, tmp_path)), 2)


@pytest.mark.parametrize("key", ["total", "accepted"])
def test_certificates_whose_counts_differ_from_the_manifest_profile_are_refused(
        tmp_path, capsys, key):
    records, manifest = _fixture_inputs()
    profile = manifest["profile"]
    assert profile["total"] == len(records)
    assert profile["accepted"] == sum(r["gtrex"]["grounded"] for r in records)
    manifest["inputs"].pop("claims")
    if key == "total":
        records = records[1:]
        found = len(records)
    else:
        # The certificates of another run: one accepted quotation fewer.
        (first,) = [r for r in records if r["gtrex"]["verdict"] == "grounded"][:1]
        first["gtrex"].update(verdict="unlocated", grounded=False, tier=None,
                              start=None, end=None, span_text=None, contiguous=None)
        found = profile["accepted"] - 1
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "manifest's profile.{} is {}".format(key, profile[key]) in message
    assert "holds {} ".format(found) in message
    assert "come from different runs" in message


@pytest.mark.parametrize("change", [
    lambda m: m.pop("profile"),
    lambda m: m.update(profile="all"),
    lambda m: m["profile"].update(total="12", accepted=None),
])
def test_a_profile_without_integer_counts_is_not_compared(tmp_path, change):
    records, manifest = _fixture_inputs()
    manifest["inputs"].pop("claims")
    change(manifest)
    certified = _write_jsonl(tmp_path / "certified.jsonl", records[:2])
    manifest_path = tmp_path / "run.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _check_structure(_document(_exported(certified, manifest_path, tmp_path)), 2)


def test_the_export_function_maps_the_records_it_is_given():
    # Completeness is a check of the command line, on the pair of files.
    records, manifest = _fixture_inputs()
    bundle = _bundle(prov_export.export(records[:3], manifest))
    assert sum(name.startswith("_:certified-") for name in bundle["wasGeneratedBy"]) == 3


def test_a_message_is_one_line_whatever_the_input_holds(tmp_path, capsys):
    records, manifest = _fixture_inputs()
    records[1]["gtrex"]["policy_fingerprint"] = "abc\ndef ghi\x07"
    message = _refused_inputs(tmp_path, capsys, records, manifest)
    assert "certified.jsonl:2: " in message
    assert "policy abc\\ndef\\u2028ghi\\x07, but" in message
    assert prov_export._one_line("plain text, é and 水") == "plain text, é and 水"
    assert prov_export._one_line("a\r\nb\tc") == "a\\r\\nb\\tc"


def test_input_that_cannot_be_read_is_refused(tmp_path, capsys):
    good = FIXTURES / "certified.jsonl"
    message = _refused(tmp_path, capsys, tmp_path / "missing.jsonl", FIXTURES / "run.json")
    assert "missing.jsonl: cannot read" in message
    message = _refused(tmp_path, capsys, good, tmp_path / "missing.json")
    assert "missing.json: cannot read" in message

    broken = tmp_path / "broken.jsonl"
    broken.write_text(good.read_text(encoding="utf-8") + '{"claim": \n', encoding="utf-8")
    message = _refused(tmp_path, capsys, broken, FIXTURES / "run.json")
    assert "broken.jsonl:13: invalid JSON" in message

    wide = tmp_path / "wide.jsonl"
    wide.write_bytes(good.read_text(encoding="utf-8").encode("utf-16"))
    message = _refused(tmp_path, capsys, wide, FIXTURES / "run.json")
    assert "wide.jsonl: not valid UTF-8" in message

    half = tmp_path / "half.json"
    half.write_text('{"schema": ', encoding="utf-8")
    message = _refused(tmp_path, capsys, good, half)
    assert "half.json: invalid JSON" in message

    lone = tmp_path / "lone.jsonl"
    lone.write_text('{"id": "\\ud800", "claim": "x", "gtrex": {}}\n', encoding="utf-8")
    message = _refused(tmp_path, capsys, lone, FIXTURES / "run.json")
    assert "lone.jsonl:1: " in message and "surrogate" in message

    # Two inputs that the JSON reader gives up on with other errors than a
    # syntax error: a number of 6,000 digits and 100,000 nested arrays.
    digits = tmp_path / "digits.jsonl"
    digits.write_text(
        good.read_text(encoding="utf-8")
        + '{"id": ' + "7" * 6000 + ', "claim": "x", "gtrex": {}}\n',
        encoding="utf-8",
    )
    limit = getattr(sys, "get_int_max_str_digits", lambda: 0)()
    if 0 < limit < 6000:
        message = _refused(tmp_path, capsys, digits, FIXTURES / "run.json")
        assert "digits.jsonl:13: invalid JSON" in message

    # Whether Python reads 100,000 nested arrays depends on the build and on
    # the stack left (Python 3.14 on macOS and sometimes on Linux reads them).
    # Either way the input is refused: as nested too deeply, or for not being
    # a JSON object.
    nested = "[" * 100000 + "]" * 100000
    deep = tmp_path / "deep.jsonl"
    deep.write_text(nested + "\n", encoding="utf-8")
    message = _refused(tmp_path, capsys, deep, FIXTURES / "run.json")
    assert ("deep.jsonl:1: invalid JSON: nested too deeply" in message
            or "deep.jsonl:1: expected a JSON object" in message), message
    deep.write_text('{"schema": ' + nested + "}", encoding="utf-8")
    message = _refused(tmp_path, capsys, good, deep)
    assert "deep.jsonl" in message, message


def test_a_refusal_creates_no_output_file(tmp_path, capsys):
    records, _ = _fixture_inputs()
    del records[0]["gtrex"]
    certified = _write_jsonl(tmp_path / "certified.jsonl", records)
    out = tmp_path / "new.prov.json"
    assert _export(certified, FIXTURES / "run.json", out) == 1
    assert capsys.readouterr().err.startswith("prov_export: ")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["certified.jsonl"]


def test_the_export_function_raises_one_error_type():
    records, manifest = _fixture_inputs()
    broken = copy.deepcopy(records)
    del broken[1]["gtrex"]["verdict"]
    with pytest.raises(prov_export.ExportError, match=r"^line 2: certificate has no 'verdict'$"):
        prov_export.export(broken, manifest)
    with pytest.raises(prov_export.ExportError, match=r"^line 40: "):
        prov_export.export(broken[1:2], manifest, lines=[40])
    del manifest["schema"]
    with pytest.raises(prov_export.ExportError, match=r"^manifest: no 'schema'"):
        prov_export.export(records, manifest)


# ---------------------------------------------------------------------------
# Writing the output
# ---------------------------------------------------------------------------


def test_the_output_replaces_an_earlier_file_and_leaves_no_temporary_file(tmp_path):
    out = tmp_path / "out.prov.json"
    out.write_bytes(KEEP)
    assert _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", out) == 0
    assert out.read_bytes() == (FIXTURES / "run.prov.json").read_bytes()
    assert [path.name for path in tmp_path.iterdir()] == ["out.prov.json"]


def test_a_failed_write_leaves_the_earlier_output_intact(tmp_path, capsys, monkeypatch):
    seen = []

    def refuse(source, target):
        seen.append(Path(source).read_bytes())
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(prov_export.os, "replace", refuse)
    message = _refused(tmp_path, capsys, FIXTURES / "certified.jsonl", FIXTURES / "run.json")
    assert "out.prov.json: cannot write: Permission denied" in message
    # The complete document had been written beside the target first.
    assert seen == [(FIXTURES / "run.prov.json").read_bytes()]


def test_the_temporary_file_has_a_short_name_of_its_own(tmp_path, monkeypatch):
    moves = []
    replace = os.replace

    def watch(source, target):
        moves.append((Path(source), Path(target)))
        replace(source, target)

    monkeypatch.setattr(prov_export.os, "replace", watch)
    out = tmp_path / ("o" * 100 + ".prov.json")
    assert _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", out) == 0
    ((source, target),) = moves
    assert target == out and source.parent == out.parent
    # The name does not grow with the name of the output file.
    assert re.fullmatch(r"\.prov_export-[0-9a-f]{16}\.tmp", source.name)
    assert [path.name for path in tmp_path.iterdir()] == [out.name]


def test_an_output_name_near_the_length_limit_can_be_written(tmp_path):
    out = tmp_path / ("o" * 240 + ".prov.json")
    try:
        out.write_bytes(KEEP)
    except OSError:
        pytest.skip("a file name of 250 characters cannot be created here")
    assert _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", out) == 0
    assert out.read_bytes() == (FIXTURES / "run.prov.json").read_bytes()
    assert [path.name for path in tmp_path.iterdir()] == [out.name]


def test_a_file_that_already_has_the_temporary_name_is_left_alone(
    tmp_path, capsys, monkeypatch
):
    taken = "aa" * 8
    other = tmp_path / ".prov_export-{}.tmp".format(taken)
    other.write_bytes(b"not a file of this run\n")
    out = tmp_path / "out.prov.json"
    out.write_bytes(KEEP)

    # The first two names are taken; the third is free.
    tokens = iter([taken, taken, "bb" * 8])
    monkeypatch.setattr(prov_export.secrets, "token_hex", lambda size: next(tokens))
    assert _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", out) == 0
    assert next(tokens, None) is None
    assert out.read_bytes() == (FIXTURES / "run.prov.json").read_bytes()
    assert other.read_bytes() == b"not a file of this run\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == [other.name, out.name]

    # No free name at all: the export fails, and both files stay as they are.
    monkeypatch.setattr(prov_export.secrets, "token_hex", lambda size: taken)
    monkeypatch.setattr(prov_export, "TEMPORARY_NAME_ATTEMPTS", 3)
    message = _refused(tmp_path, capsys, FIXTURES / "certified.jsonl", FIXTURES / "run.json")
    assert "out.prov.json: cannot write: no free name for a temporary file" in message
    assert other.read_bytes() == b"not a file of this run\n"


def test_an_output_folder_that_does_not_exist_is_reported(tmp_path, capsys):
    out = tmp_path / "missing" / "out.prov.json"
    assert _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", out) == 1
    message = capsys.readouterr().err
    assert message.startswith("prov_export: ") and "cannot write" in message
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# Size
# ---------------------------------------------------------------------------


def test_the_export_takes_between_one_and_three_and_a_half_kilobytes_per_certificate(
    tmp_path,
):
    places = ["north quay", "upper mill", "east meadow", "old ferry landing", "salt store"]
    things = ["the grain barge", "the water wheel", "the lime kiln", "the rope walk"]
    documents, records = [], []
    for d, place in enumerate(places):
        sentences = [
            "In week {} the crew at the {} repaired {} and logged {} hours of work.".format(
                week, place, things[(d + week) % len(things)], 20 + 3 * week + d
            )
            for week in range(1, 13)
        ]
        documents.append(" ".join(sentences))
        for week, sentence in enumerate(sentences, 1):
            claim = sentence if week % 3 else sentence.replace("repaired", "sold")
            records.append({
                "id": "d{}-w{:02d}".format(d + 1, week),
                "model": "model-{}".format("ab"[week % 2]),
                "source": documents[d],
                "claim": claim,
            })
    assert len(records) == 60
    certified, manifest = _gtrex(tmp_path / "run", "verify", records)
    verdicts = [record["gtrex"]["verdict"] for record in _read_jsonl(certified)]
    assert verdicts.count("grounded") == 40 and verdicts.count("unlocated") == 20
    data = _exported(certified, manifest, tmp_path)
    _check_structure(_document(data), 60)
    per_certificate = len(data) / 60 / 1024
    assert 1.0 <= per_certificate <= 3.5


# ---------------------------------------------------------------------------
# --check and the reference library
# ---------------------------------------------------------------------------


def test_check_without_the_library_stops_before_anything_is_written(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.setitem(sys.modules, "prov", None)
    monkeypatch.setitem(sys.modules, "prov.model", None)
    message = _refused(
        tmp_path, capsys, FIXTURES / "certified.jsonl", FIXTURES / "run.json", "--check"
    )
    assert "--check needs the reference 'prov' package" in message
    assert "pip install prov" in message
    new = tmp_path / "new.prov.json"
    assert _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", new, "--check") == 1
    assert not new.exists()


def test_the_library_is_not_needed_without_check(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "prov", None)
    monkeypatch.setitem(sys.modules, "prov.model", None)
    out = tmp_path / "out.prov.json"
    assert _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", out) == 0
    assert out.read_bytes() == (FIXTURES / "run.prov.json").read_bytes()
    # The script can also be loaded without the library: it imports it only
    # inside the check, not when the file is read.
    fresh = _load_script()
    assert fresh is not prov_export
    out.unlink()
    code = fresh.main(
        [str(FIXTURES / "certified.jsonl"), str(FIXTURES / "run.json"), "-o", str(out)]
    )
    assert code == 0
    assert out.read_bytes() == (FIXTURES / "run.prov.json").read_bytes()


def test_a_report_that_cannot_be_printed_stops_the_export_before_it_writes(
    tmp_path, capsys, monkeypatch
):
    class Gone:
        """A standard output whose reader has gone away."""

        def write(self, text):
            raise OSError(errno.EPIPE, "Broken pipe")

        def flush(self):
            raise OSError(errno.EPIPE, "Broken pipe")

    # Stand-ins for the library: this test is about the order of the steps.
    monkeypatch.setitem(sys.modules, "prov", types.ModuleType("prov"))
    monkeypatch.setitem(sys.modules, "prov.model", types.ModuleType("prov.model"))
    monkeypatch.setattr(prov_export, "check", lambda text: ("document\nendDocument", 1, 116))
    monkeypatch.setattr(sys, "stdout", Gone())
    message = _refused(
        tmp_path, capsys, FIXTURES / "certified.jsonl", FIXTURES / "run.json", "--check"
    )
    assert "--check cannot print its report, nothing was written: Broken pipe" in message


def _reference_library():
    """``prov.model``, or a skip; a failure when the environment requires it."""
    if os.environ.get("GTREX_REQUIRE_PROV") == "1":
        try:
            import prov.model
        except ImportError as error:
            pytest.fail(
                "GTREX_REQUIRE_PROV=1, but the reference 'prov' library cannot be "
                "imported: {}".format(error)
            )
        return prov.model
    return pytest.importorskip("prov.model")


def _round_trip(model, data):
    text = data.decode("utf-8")
    document = model.ProvDocument.deserialize(content=text, format="json")
    again = model.ProvDocument.deserialize(
        content=document.serialize(format="json"), format="json"
    )
    assert document == again
    bundles = list(document.bundles)
    assert len(bundles) == 1
    assert [str(namespace.uri) for namespace in document.namespaces] == [prov_export.NAMESPACE]
    return document, bundles[0]


def _check_with_library(model, data, records):
    document, bundle = _round_trip(model, data)
    plain = _bundle(json.loads(data.decode("utf-8")))
    assert str(bundle.identifier).startswith("g:manifest-")
    assert len(bundle.get_records()) == sum(len(section) for section in plain.values())

    # Typed derivations: one prov:Quotation per certified span.
    spans = [
        record for record in records
        if record["gtrex"]["grounded"] and record["gtrex"]["contiguous"]
    ]
    derivations = bundle.get_records(model.ProvDerivation)
    assert len(derivations) == len(spans)
    quotation = document.valid_qualified_name("prov:Quotation")
    for derivation in derivations:
        assert derivation.get_asserted_types() == {quotation}

    # Locations: on the certified spans and nowhere else.
    located = {
        str(entity.identifier): entity.get_attribute(model.PROV_LOCATION)
        for entity in bundle.get_records(model.ProvEntity)
        if entity.get_attribute(model.PROV_LOCATION)
    }
    assert sorted(located.values(), key=sorted) == sorted(
        ({"char={},{}".format(r["gtrex"]["start"], r["gtrex"]["end"])} for r in spans),
        key=sorted,
    )
    assert all(name.startswith("g:span-") for name in located)

    # The association of the run with gtrex names the plan.
    planned = [
        record for record in bundle.get_records(model.ProvAssociation)
        if record.get_attribute(model.PROV_ATTR_PLAN)
    ]
    assert len(planned) == 1
    (plan,) = planned[0].get_attribute(model.PROV_ATTR_PLAN)
    (plan_entity,) = bundle.get_record(plan)
    assert plan_entity.get_asserted_types() == {document.valid_qualified_name("prov:Plan")}
    (run,) = planned[0].get_attribute(model.PROV_ATTR_ACTIVITY)
    assert str(run).startswith("g:run-")
    return document, bundle


def test_round_trip_of_the_fixture_through_the_reference_library():
    model = _reference_library()
    records = _read_jsonl(FIXTURES / "certified.jsonl")
    _check_with_library(model, (FIXTURES / "run.prov.json").read_bytes(), records)


def test_round_trip_of_the_full_run_through_the_reference_library(full_run):
    model = _reference_library()
    document, bundle = _check_with_library(model, full_run["data"], full_run["records"])
    (stitched,) = bundle.get_record(document.valid_qualified_name("g:result-r07"))
    assert stitched.get_attribute(document.valid_qualified_name("g:grounded")) == {True}
    assert not stitched.get_attribute(model.PROV_LOCATION)


def test_round_trip_of_escaped_names_through_the_reference_library(awkward_run):
    model = _reference_library()
    records = _read_jsonl(awkward_run["certified"])
    document, bundle = _check_with_library(model, awkward_run["data"], records)
    record_id = document.valid_qualified_name("g:recordId")
    kept = {
        str(entity.identifier): entity.get_attribute(record_id)
        for entity in bundle.get_records(model.ProvEntity)
        if entity.get_attribute(record_id)
    }
    assert kept == {
        "g:result-r%209": {"r 9"},
        **{"g:span-" + name: {raw}
           for raw, name in zip(AWKWARD_IDS, AWKWARD_NAMES, strict=True)},
    }


def test_round_trip_of_the_example_run_through_the_reference_library():
    model = _reference_library()
    data = (EXAMPLE / "run.prov.json").read_bytes()
    _check_with_library(model, data, _read_jsonl(EXAMPLE / "certified.jsonl"))
    provn, bundles, records = prov_export.check(data.decode("utf-8"))
    assert (bundles, records) == (1, EXAMPLE_PROV_RECORDS)
    assert provn.startswith("document")


def test_check_with_the_library_validates_then_writes(tmp_path, capsys):
    _reference_library()
    out = tmp_path / "out.prov.json"
    capsys.readouterr()
    code = _export(FIXTURES / "certified.jsonl", FIXTURES / "run.json", out, "--check")
    captured = capsys.readouterr()
    assert code == 0 and captured.err == ""
    assert out.read_bytes() == (FIXTURES / "run.prov.json").read_bytes()
    assert captured.out.startswith("document")
    assert captured.out.endswith(
        "valid PROV-JSON: 1 bundle(s), 116 records, round trip unchanged\n"
    )


def test_a_round_trip_that_changes_the_document_stops_the_export(
    tmp_path, capsys, monkeypatch
):
    model = _reference_library()
    serialize = model.ProvDocument.serialize

    def lossy(self, *args, **kwargs):
        # A serializer that loses every record: what comes back is not what went in.
        return serialize(model.ProvDocument(), *args, **kwargs)

    monkeypatch.setattr(model.ProvDocument, "serialize", lossy)
    message = _refused(
        tmp_path, capsys, FIXTURES / "certified.jsonl", FIXTURES / "run.json", "--check"
    )
    assert "--check failed, nothing was written" in message
    assert "round trip changed the document" in message


def test_check_with_a_reader_that_went_away_keeps_the_earlier_output(tmp_path):
    _reference_library()
    out = tmp_path / "out.prov.json"
    out.write_bytes(KEEP)
    # A pipe whose read end is closed, as when the next program in a pipeline
    # has ended. A separate process, so that the interpreter's last flush of
    # its standard output is part of the test.
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), str(FIXTURES / "certified.jsonl"),
             str(FIXTURES / "run.json"), "-o", str(out), "--check"],
            stdout=write_end, stderr=subprocess.PIPE,
        )
    finally:
        os.close(write_end)
    _, error = process.communicate(timeout=120)
    lines = error.decode("utf-8", "replace").splitlines()
    assert process.returncode == 1, lines
    assert len(lines) == 1
    assert lines[0].startswith(
        "prov_export: --check cannot print its report, nothing was written: "
    )
    assert out.read_bytes() == KEEP
    assert [path.name for path in tmp_path.iterdir()] == ["out.prov.json"]


def _accepted_by_the_library(model, document):
    """Round-trip a document of ``export`` and run the script's own check on it."""
    text = json.dumps(document, indent=1, ensure_ascii=False)
    loaded, bundle = _round_trip(model, text.encode("utf-8"))
    provn, bundles, _ = prov_export.check(text)
    assert bundles == 1 and provn.startswith("document")
    return loaded, bundle


def test_escaped_manifest_values_and_long_offsets_pass_the_reference_library():
    model = _reference_library()
    records, manifest = _fixture_inputs()
    manifest["policy_fingerprint"] = "a b"
    manifest["tool"]["version"] = "1!2.0+local 1"
    for record in records:
        record["gtrex"]["policy_fingerprint"] = "a b"
        if record["gtrex"]["source_sha256"].startswith("e9e9"):
            record["gtrex"]["source_sha256"] = "not a digest/at all"
    records[0]["gtrex"].update(start=2 ** 31 - 1, end=2 ** 31, span_text="x")
    records[1]["id"] = "run"
    records[2]["id"] = None
    document, bundle = _accepted_by_the_library(model, prov_export.export(records, manifest))
    assert str(bundle.identifier).startswith("g:manifest-a%20b-")
    (span,) = bundle.get_record(document.valid_qualified_name("g:span-r01"))
    assert span.get_attribute(document.valid_qualified_name("g:start")) == {2 ** 31 - 1}
    # The library keeps an unbounded integer as a typed literal.
    (end,) = span.get_attribute(document.valid_qualified_name("g:end"))
    assert (str(end.value), str(end.datatype)) == ("2147483648", "xsd:integer")
    assert bundle.get_record(document.valid_qualified_name("g:gtrex-1!2.0+local%201"))
    assert bundle.get_record(document.valid_qualified_name("g:span-3"))
    # Both associations of the id "run" are there, and only one has the plan.
    associations = bundle.get_records(model.ProvAssociation)
    planned = [item for item in associations if item.get_attribute(model.PROV_ATTR_PLAN)]
    assert len(planned) == 1
    assert len(associations) == 1 + sum(1 for row in CLAIMS if row[1] is not None)


def test_a_document_the_library_rejects_is_not_written(tmp_path, capsys, monkeypatch):
    _reference_library()

    def reject(text):
        raise prov_export.ExportError("PROV-JSON round trip changed the document")

    monkeypatch.setattr(prov_export, "check", reject)
    message = _refused(
        tmp_path, capsys, FIXTURES / "certified.jsonl", FIXTURES / "run.json", "--check"
    )
    assert "--check failed, nothing was written" in message
    assert "round trip changed the document" in message
