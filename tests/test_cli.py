import json
import random

import pytest

from gtrex import LEGACY_REPAIR_THRESHOLD
from gtrex.cli import main

SOURCE = (
    "We depend on a limited number of suppliers for key components, and the "
    "loss of any of these suppliers could materially and adversely affect our "
    "results of operations. "
    "Operating loss was ($10.0 million) for the year ended December 31, 2023. "
    "Our “Advanced Materials” segment generated revenue of $88.5 million."
)

CLAIMS = [
    {"id": "a", "claim": "We depend on a limited number of suppliers for key components"},
    {"id": "b", "claim": 'Our "Advanced Materials" segment generated revenue of $88.5 million.'},
    {"id": "c", "claim": "Operating loss was $100 million"},
    {"id": "d", "claim": "The Company plans to open twelve new distribution centres."},
    {"id": "e", "claim": "loss of these suppliers could materially affect our results"},
]
THRESHOLD = str(LEGACY_REPAIR_THRESHOLD)


def _write_claims(path, records):
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")
    return path


@pytest.fixture
def claims_file(tmp_path):
    return _write_claims(
        tmp_path / "claims.jsonl", [{**record, "source": SOURCE} for record in CLAIMS]
    )


def _read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_explain_prints_every_tier_and_its_soundness(capsys):
    assert main(["explain"]) == 0
    out = capsys.readouterr().out
    for tier in ("exact", "whitespace", "typography", "case", "skeleton"):
        assert tier in out
    assert "UNSOUND" in out
    assert "accept through here" in out
    assert "repair_threshold" in out
    assert "verifier_revision" in out


def test_verify_emits_certificates_and_a_manifest(claims_file, tmp_path, capsys):
    out_path = tmp_path / "out.jsonl"
    manifest_path = tmp_path / "manifest.json"
    code = main(
        ["verify", str(claims_file), "-o", str(out_path), "--manifest", str(manifest_path)]
    )
    assert code == 0

    records = _read_jsonl(out_path)
    assert len(records) == len(CLAIMS)
    by_id = {r["id"]: r["gtrex"] for r in records}
    assert by_id["a"]["tier"] == "exact" and by_id["a"]["grounded"]
    assert by_id["b"]["tier"] == "typography" and by_id["b"]["grounded"]
    assert by_id["c"]["tier"] == "skeleton" and not by_id["c"]["grounded"]
    assert by_id["d"]["verdict"] == "unlocated"
    # The inline source is not echoed back into every output record.
    assert all("source" not in record for record in records)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["policy_fingerprint"]) == 16
    assert manifest["policy"]["schema"] == "gtrex/policy/2"
    assert next(t["name"] for t in manifest["policy"]["ladder"]) == "exact"
    assert manifest["profile"]["total"] == len(CLAIMS)
    assert manifest["inputs"]["claims"] == len(CLAIMS)

    err = capsys.readouterr().err
    assert "grounded through tier" in err


def test_output_keeps_the_input_order_across_sources(tmp_path):
    other = "A second document about entirely different matters."
    records = [
        {"id": "r1", "claim": "We depend on a limited number of suppliers", "source": SOURCE},
        {"id": "r2", "claim": "entirely different matters", "source": other},
        {"id": "r3", "claim": "Operating loss was ($10.0 million)", "source": SOURCE},
        {"id": "r4", "claim": "A second document", "source": other},
    ]
    path = _write_claims(tmp_path / "claims.jsonl", records)
    out_path = tmp_path / "out.jsonl"
    assert main(["verify", str(path), "-o", str(out_path)]) == 0
    assert [r["id"] for r in _read_jsonl(out_path)] == ["r1", "r2", "r3", "r4"]


def test_an_existing_output_field_is_refused_unless_replaced(tmp_path):
    record = {"id": "x", "claim": "We depend on a limited number of suppliers",
              "source": SOURCE, "gtrex": {"from": "an earlier run"}}
    path = _write_claims(tmp_path / "claims.jsonl", [record])
    out_path = tmp_path / "out.jsonl"
    with pytest.raises(SystemExit, match="already has a 'gtrex' field"):
        main(["verify", str(path), "-o", str(out_path)])
    assert main(["verify", str(path), "-o", str(out_path), "--replace-existing"]) == 0
    assert _read_jsonl(out_path)[0]["gtrex"]["grounded"] is True


def test_verify_reads_source_from_disk_without_translating_newlines(tmp_path):
    source_path = tmp_path / "doc.txt"
    source_path.write_bytes("Header line\r\nWe depend on a limited number of suppliers.".encode())
    claims = tmp_path / "claims.jsonl"
    claims.write_text(
        json.dumps({"id": "a", "claim": "We depend on a limited number of suppliers",
                    "source_path": "doc.txt"}) + "\n",
        encoding="utf-8",
    )
    out_path = tmp_path / "out.jsonl"
    assert main(["verify", str(claims), "-o", str(out_path), "--root", str(tmp_path)]) == 0
    certificate = _read_jsonl(out_path)[0]["gtrex"]
    assert certificate["grounded"]
    # Offsets count the file's own characters, CRLF included.
    assert certificate["start"] == len("Header line\r\n")


def test_verify_cli_can_bind_claim_to_stored_offsets(tmp_path):
    source = "debt was paid. debt was paid."
    claim = "debt was paid."
    path = _write_claims(tmp_path / "offsets.jsonl", [
        {"claim": claim, "source": source, "start": 1, "end": 1 + len(claim)},
    ])
    output = tmp_path / "verified.jsonl"
    assert main(["verify", str(path), "--at-offsets", "-o", str(output)]) == 0
    certificate = _read_jsonl(output)[0]["gtrex"]
    assert not certificate["grounded"]
    assert certificate["requested_span"] == [1, 1 + len(claim)]
    assert certificate["found_elsewhere"] is True
    with pytest.raises(SystemExit, match="requires start and end"):
        main(["verify", str(_write_claims(tmp_path / "missing.jsonl", [
            {"claim": claim, "source": source},
        ])), "--at-offsets", "-o", str(output)])


def test_repair_defaults_to_the_uncalibrated_threshold(claims_file, tmp_path, capsys):
    default_out, default_manifest = tmp_path / "default.jsonl", tmp_path / "default.json"
    flag_out, flag_manifest = tmp_path / "flag.jsonl", tmp_path / "flag.json"
    assert main(["repair", str(claims_file), "-o", str(default_out),
                 "--manifest", str(default_manifest)]) == 0
    assert "default 0.65, which was never calibrated" in capsys.readouterr().err
    assert main(["repair", str(claims_file), "-o", str(flag_out), "--threshold", THRESHOLD,
                 "--manifest", str(flag_manifest)]) == 0
    assert "never calibrated" not in capsys.readouterr().err
    default_records, flag_records = _read_jsonl(default_out), _read_jsonl(flag_out)
    # Same decisions as an explicit 0.65 ...
    for left, right in zip(default_records, flag_records, strict=True):
        assert left["claim"] == right["claim"]
        assert left["gtrex"]["action"] == right["gtrex"]["action"]
        assert left["gtrex"]["threshold"] == right["gtrex"]["threshold"] == 0.65
    # ... but every output says where its threshold came from.
    assert {r["gtrex"]["threshold_source"] for r in default_records} == {"default"}
    assert {r["gtrex"]["threshold_source"] for r in flag_records} == {"policy"}
    default_doc = json.loads(default_manifest.read_text(encoding="utf-8"))
    flag_doc = json.loads(flag_manifest.read_text(encoding="utf-8"))
    assert default_doc["inputs"]["repair_threshold"] == 0.65
    assert default_doc["inputs"]["repair_threshold_source"] == "default"
    assert flag_doc["inputs"]["repair_threshold_source"] == "threshold_flag"
    # The policy fingerprint keeps an unset threshold distinct from a chosen one.
    assert default_doc["policy"]["repair_threshold"] is None
    assert default_doc["policy_fingerprint"] != flag_doc["policy_fingerprint"]


def test_repair_rewrites_claims_to_source_text(claims_file, tmp_path):
    out_path = tmp_path / "repaired.jsonl"
    manifest_path = tmp_path / "manifest.json"
    assert main(
        ["repair", str(claims_file), "-o", str(out_path), "--threshold", THRESHOLD,
         "--manifest", str(manifest_path)]
    ) == 0
    records = {r["id"]: r for r in _read_jsonl(out_path)}
    # The typography near-miss now carries the document's own curly quotes.
    assert "“Advanced Materials”" in records["b"]["claim"]
    # The paraphrase was replaced by a real source span, and the model's own
    # wording is kept next to both certificates.
    assert records["e"]["claim"] in SOURCE
    assert records["e"]["gtrex"]["action"] == "substituted"
    assert records["e"]["gtrex"]["claim_original"] == CLAIMS[4]["claim"]
    assert records["e"]["gtrex"]["before"]["grounded"] is False
    assert records["e"]["gtrex"]["after"]["grounded"] is True
    # The changed figure was refused rather than quietly rewritten.
    assert records["c"]["gtrex"]["action"] == "rejected"
    assert records["c"]["gtrex"]["stage"] == "numeric_guard"
    # The manifest profiles the claims as given: the substituted paraphrase is
    # not counted as an exact match.
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["profile"]["by_tier"].get("exact", 0) == 1


def test_repair_can_drop_rejected_claims(claims_file, tmp_path):
    out_path = tmp_path / "repaired.jsonl"
    assert main(
        ["repair", str(claims_file), "-o", str(out_path), "--threshold", THRESHOLD,
         "--drop-rejected"]
    ) == 0
    ids = {r["id"] for r in _read_jsonl(out_path)}
    assert "d" not in ids  # the fabrication is gone


def test_sensitivity_reports_the_spread(claims_file, capsys):
    assert main(["sensitivity", str(claims_file)]) == 0
    out = capsys.readouterr().out
    assert "strict" in out and "permissive" in out
    assert "percentage points" in out


def test_cli_flags_override_the_policy(claims_file, tmp_path):
    out_path = tmp_path / "out.jsonl"
    assert main(
        ["verify", str(claims_file), "-o", str(out_path),
         "--accept-through", "skeleton", "--allow-unsound"]
    ) == 0
    by_id = {r["id"]: r["gtrex"] for r in _read_jsonl(out_path)}
    assert by_id["c"]["grounded"] is True  # now counted, unsoundly


def _labelled(path, n=800, seed=0, groups=True):
    rng = random.Random(seed)
    with path.open("w", encoding="utf-8") as handle:
        for i in range(n):
            faithful = rng.random() < 0.7
            score = rng.gauss(0.8, 0.1) if faithful else rng.gauss(0.45, 0.12)
            record = {"score": max(0.0, min(1.0, score)), "faithful": faithful}
            if groups:
                record["group"] = "doc{}".format(i)
            handle.write(json.dumps(record) + "\n")
    return path


def test_calibrate_reports_both_guarantees_at_full_precision(tmp_path, capsys):
    path = _labelled(tmp_path / "labelled.jsonl")
    report_path = tmp_path / "calibration.json"
    assert main(["calibrate", str(path), "-o", str(report_path), "--compare", "0.65"]) == 0
    out = capsys.readouterr().out
    assert "Risk-controlled threshold" in out
    assert "Coverage threshold" in out
    assert "Hand-picked threshold 0.65" in out
    assert "round up" in out

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["risk"]["method"] == "learn_then_test_binomial"
    assert report["compare"]["threshold"] == 0.65
    threshold = report["risk"]["threshold"]
    assert repr(threshold) in out  # printed exactly as stored


def test_calibrate_refuses_string_labels(tmp_path):
    path = tmp_path / "labelled.jsonl"
    path.write_text(json.dumps({"score": 0.9, "faithful": "false"}) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="must be JSON true or false"):
        main(["calibrate", str(path)])


def test_calibrate_refuses_repeated_groups_unless_allowed(tmp_path, capsys):
    path = tmp_path / "labelled.jsonl"
    rows = [
        {"score": 0.95, "faithful": True, "group": "doc1"},
        {"score": 0.9, "faithful": True, "group": "doc1"},
        {"score": 0.3, "faithful": False, "group": "doc2"},
    ]
    _write_claims(path, rows)
    # A requested calibration that fails is a failed command (since 0.1.0a2).
    assert main(["calibrate", str(path)]) == 1
    assert "independent" in capsys.readouterr().err


def test_invalid_json_fails_with_a_located_message(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"claim": "ok", "source": "ok"}\nnot json\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="invalid JSON"):
        main(["verify", str(path), "-o", "-"])


def test_record_without_a_source_fails_clearly(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps({"claim": "orphan"}) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="neither 'source' nor 'source_path'"):
        main(["verify", str(path), "-o", "-"])
