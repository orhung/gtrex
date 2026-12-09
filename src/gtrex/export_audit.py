"""Check whether a CSV export retained evidence for its populated answers.

This is a *completeness* gate, not quotation verification. Evidence text that
survives an export still needs a source and a GTREX certificate.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import unicodedata
from pathlib import Path
from typing import Any, Mapping

_EMPTY_EVIDENCE = frozenset({
    "null", "none", "n/a", "n.a.", "na", "nan", "-", "?", "not found",
    "none found", "not available", "missing", "no evidence", '""', "''",
})


def _has_evidence(value: str) -> bool:
    # Format controls alone (including zero-width spaces) are not evidence.
    visible = "".join(
        char for char in value
        if unicodedata.category(char) != "Cf" and char != "\u034f"
    ).strip()
    if not visible or visible.casefold() in _EMPTY_EVIDENCE:
        return False
    if visible[0] in '[{"':
        try:
            decoded = json.loads(visible)
        except json.JSONDecodeError:
            return True  # This may be a literal quotation beginning with a bracket.
        def substantive(item: Any) -> bool:
            if item is None:
                return False
            if isinstance(item, str):
                return _has_evidence(item)
            if isinstance(item, (list, dict)):
                values = item.values() if isinstance(item, dict) else item
                return any(substantive(part) for part in values)
            return True
        return substantive(decoded)
    return True


def audit_evidence_csv(
    path: str | Path, *, answer_prefix: str = "Q", evidence_suffix: str = "_evidence",
    evidence_map: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Count populated answer cells whose matching evidence cell is absent.

    Column ``Q1_value`` pairs with ``Q1_value_evidence`` by default. Pass
    ``evidence_map`` when several answer columns share a question-level
    evidence field. A cell
    counts as populated when it is nonempty after stripping whitespace; no
    inference about null sentinels or semantic answer quality is made.
    """
    if not answer_prefix or not evidence_suffix:
        raise ValueError("answer_prefix and evidence_suffix must be nonempty")
    path = Path(path)
    # Parse the same immutable byte snapshot that the report hashes.
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    overrides = dict(evidence_map or {})
    if any(not isinstance(key, str) or not isinstance(value, str) or not value.strip()
           for key, value in overrides.items()):
        raise ValueError("evidence_map must map answer-column names to evidence-column names")
    with io.StringIO(data.decode("utf-8-sig"), newline="") as handle:
        old_field_limit = csv.field_size_limit()
        csv.field_size_limit(max(old_field_limit, 32 * 1024 * 1024))
        try:
            return _audit_rows(
                path, digest, csv.DictReader(handle, strict=True), answer_prefix,
                evidence_suffix, overrides,
            )
        finally:
            csv.field_size_limit(old_field_limit)


def _audit_rows(
    path: Path, digest: str, reader: csv.DictReader, answer_prefix: str,
    evidence_suffix: str, overrides: dict[str, str],
) -> dict[str, Any]:
    columns = reader.fieldnames
    if not columns:
        raise ValueError("CSV has no header")
    if len(columns) != len(set(columns)):
        raise ValueError("CSV has duplicate column names")
    # A mapped Q-prefixed evidence field must identify itself as such. Otherwise
    # a map could silently reclassify a real answer column as evidence.
    evidence_names = {
        value for value in overrides.values()
        if not value.startswith(answer_prefix)
        or value.endswith((evidence_suffix, "_quote"))
    }
    answers = [
        name for name in columns
        if name.startswith(answer_prefix)
        and (answer_prefix != "Q" or name[len(answer_prefix):len(answer_prefix) + 1].isdigit())
        and not name.endswith(evidence_suffix)
        and name not in evidence_names
    ]
    if not answers:
        raise ValueError("CSV has no answer columns with prefix {!r}".format(answer_prefix))
    unknown = sorted(set(overrides) - set(answers))
    if unknown:
        raise ValueError("evidence_map names unknown answer columns: {}".format(unknown))
    pairings = {answer: overrides.get(answer, answer + evidence_suffix)
                for answer in answers}
    if any(evidence in answers for evidence in pairings.values()):
        raise ValueError("evidence_map cannot use an answer column as evidence")
    missing_columns = list(dict.fromkeys(
        evidence for evidence in pairings.values() if evidence not in columns
    ))
    rows = populated = evidenced = missing_cells = evidence_without_answer = 0
    for row in reader:
        rows += 1
        if None in row or any(value is None for value in row.values()):
            raise ValueError(
                "CSV row {} has a different number of columns".format(rows + 1)
            )
        for answer in answers:
            answer_present = bool(row[answer].strip())
            evidence = row.get(pairings[answer], "")
            evidence_present = _has_evidence(evidence)
            populated += answer_present
            evidenced += answer_present and evidence_present
            missing_cells += answer_present and not evidence_present
            evidence_without_answer += not answer_present and evidence_present
    return {
        "schema": "gtrex/evidence-csv-audit/1",
        "file": str(path),
        "sha256": digest,
        "answer_prefix": answer_prefix,
        "evidence_suffix": evidence_suffix,
        "rows": rows,
        "answer_columns": answers,
        "evidence_columns_for_answers": pairings,
        "missing_evidence_columns": missing_columns,
        "populated_answer_cells": populated,
        "answer_cells_with_evidence": evidenced,
        "answer_cells_missing_evidence": missing_cells,
        "evidence_cells_without_answer": evidence_without_answer,
        "empty_export": rows == 0,
        "complete": rows > 0 and not missing_columns and missing_cells == 0,
        "scope": "export evidence completeness only; no source grounding or answer correctness",
    }
