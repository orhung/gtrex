import csv
import hashlib
import json
from pathlib import Path

import pytest

from gtrex.cli import main
from gtrex.export_audit import audit_evidence_csv


def test_evidence_export_gate_counts_populated_cells_without_grounding_claim(tmp_path):
    path = tmp_path / "export.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "Q1", "Q1_evidence", "Q2", "Q2_evidence"])
        writer.writerow(["a", "12", "The reported value was 12.", "", ""])
        writer.writerow(["b", "0", "", "18", "evidence for 18"])
        writer.writerow(["c", "", "orphan evidence", "", ""])
    report = audit_evidence_csv(path)
    assert report["rows"] == 3
    assert report["populated_answer_cells"] == 3
    assert report["answer_cells_with_evidence"] == 2
    assert report["answer_cells_missing_evidence"] == 1
    assert report["evidence_cells_without_answer"] == 1
    assert not report["complete"]
    assert "no source grounding" in report["scope"]
    output = tmp_path / "report.json"
    assert main(["audit-export", str(path), "-o", str(output)]) == 1
    report_text = output.read_text(encoding="utf-8")
    assert json.loads(report_text)["answer_cells_missing_evidence"] == 1


def test_evidence_export_gate_fails_when_all_evidence_columns_were_dropped(tmp_path):
    path = tmp_path / "dropped.csv"
    path.write_text("id,Q1,Q2\na,12,\nb,,18\n", encoding="utf-8")
    report = audit_evidence_csv(path)
    assert report["missing_evidence_columns"] == ["Q1_evidence", "Q2_evidence"]
    assert report["answer_cells_missing_evidence"] == 2
    assert not report["complete"]


def test_evidence_export_gate_accepts_complete_csv_but_not_as_grounding(tmp_path):
    path = tmp_path / "complete.csv"
    path.write_text("id,Q1,Q1_evidence\na,12,Some unverified text\n", encoding="utf-8")
    report = audit_evidence_csv(path)
    assert report["complete"]
    assert main(["audit-export", str(path), "-o", str(tmp_path / "result.json")]) == 0
    assert "no source grounding" in report["scope"]


def test_evidence_export_gate_rejects_ambiguous_or_broken_csv(tmp_path):
    duplicate = tmp_path / "duplicate.csv"
    duplicate.write_text("Q1,Q1\na,b\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        audit_evidence_csv(duplicate)
    broken = tmp_path / "broken.csv"
    broken.write_text("Q1,Q1_evidence\na\n", encoding="utf-8")
    with pytest.raises(ValueError, match="different number"):
        audit_evidence_csv(broken)


def test_grouped_question_evidence_can_cover_several_answer_columns(tmp_path):
    path = tmp_path / "grouped.csv"
    path.write_text(
        "Q3_beginning,Q3_ending,Q3_rollforward_evidence\n12,18,Table row 12 to 18\n",
        encoding="utf-8",
    )
    mapping = {"Q3_beginning": "Q3_rollforward_evidence",
               "Q3_ending": "Q3_rollforward_evidence"}
    assert not audit_evidence_csv(path)["complete"]
    report = audit_evidence_csv(path, evidence_map=mapping)
    assert report["complete"] and report["answer_cells_with_evidence"] == 2
    map_path = tmp_path / "map.json"
    map_path.write_text(json.dumps(mapping), encoding="utf-8")
    assert main(["audit-export", str(path), "--evidence-map", str(map_path),
                 "-o", str(tmp_path / "report.json")]) == 0
    with pytest.raises(ValueError, match="answer column"):
        audit_evidence_csv(path, evidence_map={"Q3_beginning": "Q3_ending"})

    example_path = Path(__file__).resolve().parents[1] / "docs" / "EVIDENCE_MAP.example.json"
    example_map = json.loads(example_path.read_text(encoding="utf-8"))
    full = tmp_path / "complete_grouped_shape.csv"
    evidence_columns = list(dict.fromkeys(example_map.values()))
    with full.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(example_map) + evidence_columns)
        writer.writerow(["1"] * len(example_map) + ["quoted table row"] * len(evidence_columns))
    assert audit_evidence_csv(full, evidence_map=example_map)["complete"]


@pytest.mark.parametrize("placeholder", ["null", "None", "N/A", "[]", "{}", "\u200b"])
def test_placeholder_or_invisible_evidence_does_not_pass(tmp_path, placeholder):
    path = tmp_path / "placeholder.csv"
    path.write_text("Q1,Q1_evidence\n12,{}\n".format(placeholder), encoding="utf-8")
    report = audit_evidence_csv(path)
    assert not report["complete"]
    assert report["answer_cells_missing_evidence"] == 1


def test_header_only_export_does_not_pass(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("Q1,Q1_evidence\n", encoding="utf-8")
    report = audit_evidence_csv(path)
    assert report["empty_export"] and not report["complete"]


@pytest.mark.parametrize("placeholder", [
    "-", "N.A.", "not found", "none found", "?", '[""]', "[null]",
    '"not found"', "\u034f",
])
def test_additional_empty_evidence_placeholders_fail(tmp_path, placeholder):
    path = tmp_path / "placeholder.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Q1", "Q1_evidence"])
        writer.writerow(["12", placeholder])
    assert not audit_evidence_csv(path)["complete"]


def test_non_question_column_is_not_an_answer_and_mapped_q_quote_is_evidence(tmp_path):
    path = tmp_path / "mapped.csv"
    path.write_text(
        "Quarter,Q3_value,Q3_quote\n2026Q1,12,The source states 12.\n",
        encoding="utf-8",
    )
    report = audit_evidence_csv(path, evidence_map={"Q3_value": "Q3_quote"})
    assert report["complete"]
    assert report["answer_columns"] == ["Q3_value"]


def test_audit_hashes_the_parsed_bytes_and_accepts_large_evidence(tmp_path):
    path = tmp_path / "large.csv"
    evidence = "source " * 20000
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Q1", "Q1_evidence"])
        writer.writerow(["12", evidence])
    report = audit_evidence_csv(path)
    assert report["complete"]
    assert report["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_numeric_zero_can_be_literal_table_evidence(tmp_path):
    path = tmp_path / "zero.csv"
    path.write_text("Q1,Q1_evidence\n0,0\n", encoding="utf-8")
    assert audit_evidence_csv(path)["complete"]
