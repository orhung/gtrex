"""Compare two gtrex installations record by record (an author tool, not a test).

Each installation is an *import root*: a folder that holds the ``gtrex``
package (``src`` of a checkout, or a ``pip install --target`` folder).  Each
root is run in its own ``python -I`` subprocess, so neither an installed gtrex
nor ``PYTHONPATH`` can stand in for it, and each subprocess says which copy
it imported.

    python tests/replay/compare_versions.py --a BASELINE --b src
    python tests/replay/compare_versions.py --a BASELINE --b src --claims FILE

Without ``--claims`` both roots run the synthetic corpus of the replay lock
(``corpus.py``) and every section of the fixture is compared.  With
``--claims`` they run a JSON Lines file of your own: one object per line with
a string ``claim`` and an inline ``source`` or a ``source_path``, optionally
``id``, and ``start`` and ``end`` for an offset-bound check.  Those records
are verified under STRICT, DEFAULT and PERMISSIVE and repaired under DEFAULT
at the default threshold and at 0.90; ``--marker-pattern`` declares the
parser's markers under every one of them.  A repair record holds the text
the repair stores beside the fields of ``Repair.as_dict()``, which does not
name it.

The report gives one line per section: the number of records, one SHA-256
digest per side, and the first differing record with the fields that differ.
Exit status 0 when every section is equal, 1 when one differs, 2 when a root
cannot be run.

:func:`compare_snapshots` is also what ``tests/test_replay_1_1_0.py`` uses to
compare the tree under test with the stored 1.1.0 outcomes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

REPLAY_DIR = Path(__file__).resolve().parent
TESTS_DIR = REPLAY_DIR.parent

#: Set on the CLI records whose stderr a later release may extend: the lines
#: 1.1.0 printed must all still be there, in order.  Everything else in such
#: a record (status, stdout, report) is compared exactly.
STDERR_MAY_GAIN_LINES = "lines_kept_in_order"

#: In ``differing_keys`` when a whole group or section is on one side only: it
#: is a difference even when it holds no record.
GROUP_ITSELF = "<group>"

CLAIM_POLICIES = ("strict", "default", "permissive")
CLAIM_REPAIR_RUNS = (("substitute_default_threshold", None), ("substitute_0.90", 0.9))


# --------------------------------------------------------------------------
# comparison
# --------------------------------------------------------------------------


def _normal(value: Any, key: str | None = None) -> Any:
    """A value in the form two snapshots are compared in.

    The one tolerance: a ``p_value`` is computed with the platform's math
    library, so it is compared to ten significant digits.
    """
    if isinstance(value, dict):
        return {name: _normal(item, name) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normal(item) for item in value]
    if key == "p_value" and isinstance(value, float):
        return "{:.9e}".format(value)
    return value


def canonical(value: Any) -> str:
    return json.dumps(_normal(value), sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _keeps_lines_in_order(expected: str, actual: str) -> bool:
    remaining = iter(actual.splitlines())
    return all(any(line == other for other in remaining) for line in expected.splitlines())


def first_difference(expected: Any, actual: Any, path: str = "") -> tuple[str, Any, Any] | None:
    """The first place two JSON values differ: ``(path, expected, actual)``."""
    expected, actual = _normal(expected), _normal(actual)
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in list(expected) + [key for key in actual if key not in expected]:
            where = "{}.{}".format(path, key) if path else str(key)
            if key not in actual:
                return (where, expected[key], "<absent>")
            if key not in expected:
                return (where, "<absent>", actual[key])
            found = first_difference(expected[key], actual[key], where)
            if found:
                return found
        return None
    if isinstance(expected, list) and isinstance(actual, list):
        for index, (left, right) in enumerate(zip(expected, actual, strict=False)):
            found = first_difference(left, right, "{}[{}]".format(path, index))
            if found:
                return found
        if len(expected) != len(actual):
            return ("{}.length".format(path), len(expected), len(actual))
        return None
    if isinstance(expected, str) and isinstance(actual, str) and "\n" in expected + actual:
        left, right = expected.split("\n"), actual.split("\n")
        for number, (one, other) in enumerate(zip(left, right, strict=False), 1):
            if one != other:
                return ("{} line {}".format(path, number), one, other)
        if len(left) != len(right):
            return ("{} line count".format(path), len(left), len(right))
        return None
    if type(expected) is not type(actual) or expected != actual:
        return (path, expected, actual)
    return None


def iter_groups(sections: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """``("section/group", {key: record})`` for every group of a snapshot."""
    for section, groups in sections.items():
        for group, records in groups.items():
            yield "{}/{}".format(section, group), records


def compare_snapshots(
    expected: dict[str, Any], actual: dict[str, Any]
) -> list[dict[str, Any]]:
    """Compare two snapshots' ``sections``, group by group.

    Returns one result per group, equal or not, with the count of records, a
    digest per side, the keys that differ and the first difference.  Use
    :func:`differences` to keep the unequal ones.
    """
    results: list[dict[str, Any]] = []
    actual_groups = dict(iter_groups(actual))
    seen: set[str] = set()
    for name, wanted in iter_groups(expected):
        seen.add(name)
        found = actual_groups.get(name)
        result: dict[str, Any] = {
            "section": name, "records": len(wanted), "differing_keys": [], "first": None,
        }
        if found is None:
            result["differing_keys"] = list(wanted) or [GROUP_ITSELF]
            result["first"] = (name, "<{} records>".format(len(wanted)), "<section absent>")
            result["expected_sha256"] = result["actual_sha256"] = None
            results.append(result)
            continue
        lenient_stderr = wanted.get("stderr_rule") == STDERR_MAY_GAIN_LINES
        left, right = hashlib.sha256(), hashlib.sha256()
        for key in list(wanted) + [key for key in found if key not in wanted]:
            ours = wanted[key] if key in wanted else "<absent>"
            theirs = found[key] if key in found else "<absent>"
            if (
                lenient_stderr and key == "stderr"
                and isinstance(ours, str) and isinstance(theirs, str)
                and _keeps_lines_in_order(ours, theirs)
            ):
                theirs = ours
            one, other = canonical(ours), canonical(theirs)
            left.update("{}\t{}\n".format(key, one).encode("ascii"))
            right.update("{}\t{}\n".format(key, other).encode("ascii"))
            if one != other:
                result["differing_keys"].append(key)
                if result["first"] is None:
                    where, first, second = first_difference(ours, theirs, key) or (
                        key, ours, theirs
                    )
                    result["first"] = (where, first, second)
        result["expected_sha256"] = left.hexdigest()
        result["actual_sha256"] = right.hexdigest()
        results.append(result)
    for name, found in actual_groups.items():
        if name not in seen:
            results.append({
                "section": name, "records": len(found),
                "differing_keys": list(found) or [GROUP_ITSELF],
                "first": (name, "<section absent>", "<{} records>".format(len(found))),
                "expected_sha256": None, "actual_sha256": None,
            })
    # A section without groups yields no group above; one side having it and
    # the other not is still a difference.
    for name in list(expected) + [name for name in actual if name not in expected]:
        if (name in expected) != (name in actual) and not (
            expected.get(name) or actual.get(name)
        ):
            results.append({
                "section": name + "/", "records": 0, "differing_keys": [GROUP_ITSELF],
                "first": (
                    name,
                    "<empty section>" if name in expected else "<section absent>",
                    "<empty section>" if name in actual else "<section absent>",
                ),
                "expected_sha256": None, "actual_sha256": None,
            })
    return results


def differences(results: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [result for result in results if result["differing_keys"]]


def _plain(text: Any) -> str:
    """A key or a path in ASCII on one line, so the report prints on any console."""
    return str(text).encode("unicode_escape").decode("ascii")


def _shown(value: Any, limit: int = 240) -> str:
    text = _plain(value) if isinstance(value, str) and value.startswith("<") else ascii(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def report(
    results: Sequence[dict[str, Any]], names: tuple[str, str] = ("expected", "actual"),
    only_differences: bool = False,
) -> str:
    """The comparison as text: one line per section, then each first difference."""
    lines: list[str] = []
    for result in results:
        unequal = bool(result["differing_keys"])
        if only_differences and not unequal:
            continue
        lines.append("{:<44} {:>5} records  {}  {} {}  {} {}".format(
            _plain(result["section"]), result["records"],
            "DIFFERENT ({})".format(len(result["differing_keys"])) if unequal else "equal",
            names[0], (result["expected_sha256"] or "-")[:16],
            names[1], (result["actual_sha256"] or "-")[:16],
        ))
        if unequal:
            where, first, second = result["first"]
            lines.append("    first difference: {}".format(_plain(where)))
            lines.append("      {:<9} {}".format(names[0], _shown(first)))
            lines.append("      {:<9} {}".format(names[1], _shown(second)))
            if len(result["differing_keys"]) > 1:
                lines.append("    differing keys: {}".format(
                    ", ".join(_plain(key) for key in result["differing_keys"][:12])
                    + (" ..." if len(result["differing_keys"]) > 12 else "")
                ))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# one import root, in its own interpreter
# --------------------------------------------------------------------------


def _worker_meta(root: Path) -> dict[str, Any]:
    import platform
    import unicodedata

    import gtrex

    location = Path(gtrex.__file__).resolve()
    if root.resolve() not in location.parents:
        raise SystemExit(
            "import root {} does not provide gtrex: it was imported from {}".format(
                root, location
            )
        )
    return {
        "version": gtrex.__version__, "file": str(location),
        "python": platform.python_version(), "unicode": unicodedata.unidata_version,
    }


def _claim_records(path: Path, source_root: Path | None) -> list[tuple[int, dict[str, Any]]]:
    records: list[tuple[int, dict[str, Any]]] = []
    with path.open("rb") as handle:
        for number, raw in enumerate(handle, 1):
            line = raw.decode("utf-8-sig" if number == 1 else "utf-8").strip()
            if not line:
                continue
            record = json.loads(line)
            if not isinstance(record, dict) or not isinstance(record.get("claim"), str):
                raise SystemExit("{}:{}: expected an object with a string claim".format(
                    path, number
                ))
            if ("source" in record) == ("source_path" in record):
                raise SystemExit("{}:{}: give exactly one of source and source_path".format(
                    path, number
                ))
            if "source_path" in record:
                location = Path(record["source_path"])
                if source_root is not None and not location.is_absolute():
                    location = source_root / location
                record["source_path"] = str(location)
            records.append((number, record))
    return records


def stream_line(section: str, key: str, value: Any) -> str:
    """One record of a claims stream: an ASCII JSON array on one line.

    Record ids come from the claims file and may hold any character, a line
    break included; JSON escapes keep one record on one line whatever the
    encoding of the pipe.
    """
    return json.dumps(
        [section, key, _normal(value)], sort_keys=True, ensure_ascii=True,
        separators=(",", ":"),
    ) + "\n"


def repair_record(result: Any) -> dict[str, Any]:
    """A repair as compared: ``Repair.as_dict()`` and the text it stores."""
    return {"stored_text": result.text, **result.as_dict()}


def _worker_claims(args: argparse.Namespace, out: Any) -> None:
    """Stream one :func:`stream_line` per record of a claims file."""
    import dataclasses
    import warnings

    from gtrex import DEFAULT, PERMISSIVE, STRICT, Repairer, Verifier

    builtin = {"strict": STRICT, "default": DEFAULT, "permissive": PERMISSIVE}
    changes = {"marker_pattern": args.marker_pattern} if args.marker_pattern else {}
    policies = {
        name: dataclasses.replace(builtin[name], **changes) for name in CLAIM_POLICIES
    }
    repair_policies = {
        name: dataclasses.replace(
            DEFAULT, **changes, **({} if threshold is None else {"repair_threshold": threshold})
        )
        for name, threshold in CLAIM_REPAIR_RUNS
    }
    records = _claim_records(Path(args.claims), Path(args.root) if args.root else None)
    groups: dict[str, list[int]] = {}
    for position, (_, record) in enumerate(records):
        key = (
            "inline:" + hashlib.sha256(record["source"].encode("utf-8")).hexdigest()
            if "source" in record else "path:" + record["source_path"]
        )
        groups.setdefault(key, []).append(position)

    def emit(section: str, key: str, value: Any) -> None:
        out.write(stream_line(section, key, value))

    for positions in groups.values():
        first = records[positions[0]][1]
        source = (
            first["source"] if "source" in first
            else Path(first["source_path"]).read_bytes().decode("utf-8")
        )
        verifiers = {name: Verifier(source, policy) for name, policy in policies.items()}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            repairers = {
                name: Repairer(source, policy) for name, policy in repair_policies.items()
            }
        for position in positions:
            number, record = records[position]
            key = "line {}".format(number)
            if isinstance(record.get("id"), (str, int)):
                key += " id {}".format(record["id"])
            for name, verifier in verifiers.items():
                emit("verify/" + name, key, verifier.verify(record["claim"]).as_dict())
                if "start" in record and "end" in record:
                    try:
                        bound: Any = verifier.verify_at(
                            record["claim"], record["start"], record["end"]
                        ).as_dict()
                    except (TypeError, ValueError) as error:
                        bound = {"error": "{}: {}".format(type(error).__name__, error)}
                    emit("verify_at/" + name, key, bound)
            for name, repairer in repairers.items():
                emit("repair/" + name, key, repair_record(repairer.repair(record["claim"])))


def _worker(args: argparse.Namespace) -> int:
    root = Path(args.worker)
    sys.path.insert(0, str(TESTS_DIR))
    sys.path.insert(0, str(root.resolve()))
    out = sys.stdout
    out.write(json.dumps(_worker_meta(root), ensure_ascii=True) + "\n")
    if args.claims:
        _worker_claims(args, out)
    else:
        from replay import make_golden

        out.write(json.dumps(make_golden.snapshot()["sections"], ensure_ascii=True) + "\n")
    out.flush()
    return 0


# --------------------------------------------------------------------------
# the two roots, side by side
# --------------------------------------------------------------------------


def _start(python: str, root: str, args: argparse.Namespace) -> subprocess.Popen[str]:
    command = [python, "-I", str(Path(__file__).resolve()), "--worker", root]
    if args.claims:
        command += ["--claims", str(Path(args.claims).resolve())]
        if args.marker_pattern:
            command += ["--marker-pattern", args.marker_pattern]
        if args.root:
            command += ["--root", str(Path(args.root).resolve())]
    return subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8")


def compare_streams(left: Iterable[str], right: Iterable[str]) -> list[dict[str, Any]]:
    """Compare two claim streams in step; memory use does not grow with the file."""
    state: dict[str, dict[str, Any]] = {}
    ours, theirs = iter(left), iter(right)
    while True:
        one, other = next(ours, ""), next(theirs, "")
        if not one and not other:
            break
        section, key = json.loads(one or other)[:2]
        entry = state.setdefault(section, {
            "section": section, "records": 0, "differing_keys": [], "first": None,
            "left": hashlib.sha256(), "right": hashlib.sha256(),
        })
        entry["records"] += 1
        entry["left"].update(one.encode("ascii"))
        entry["right"].update(other.encode("ascii"))
        if one == other:
            continue
        entry["differing_keys"].append(key)
        if entry["first"] is None:
            first = json.loads(one) if one else None
            second = json.loads(other) if other else None
            if first and second and first[:2] == second[:2]:
                entry["first"] = first_difference(first[2], second[2], key)
            else:
                entry["first"] = (
                    key,
                    "<record {} of {}>".format(first[1], first[0]) if first
                    else "<stream ended>",
                    "<record {} of {}>".format(second[1], second[0]) if second
                    else "<stream ended>",
                )
    results = []
    for entry in state.values():
        entry["expected_sha256"] = entry.pop("left").hexdigest()
        entry["actual_sha256"] = entry.pop("right").hexdigest()
        results.append(entry)
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare two gtrex import roots on the replay corpus or on your claims.",
    )
    parser.add_argument("--a", help="first import root (for example the installed 1.1.0 wheel)")
    parser.add_argument("--b", help="second import root (for example src)")
    parser.add_argument("--claims", help="JSON Lines of claims; default: the synthetic corpus")
    parser.add_argument("--marker-pattern", help="marker regex for every policy (with --claims)")
    parser.add_argument("--root", help="base folder for relative source_path (with --claims)")
    parser.add_argument("--python", default=sys.executable, help="interpreter for both roots")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        return _worker(args)
    if not args.a or not args.b:
        parser.error("--a and --b are required")

    left, right = _start(args.python, args.a, args), _start(args.python, args.b, args)
    assert left.stdout is not None and right.stdout is not None
    metas = []
    for name, process in (("a", left), ("b", right)):
        line = process.stdout.readline()
        if not line:
            other = right if process is left else left
            other.kill()
            process.wait()
            other.wait()
            print("root {} could not be run (see the message above)".format(name))
            return 2
        meta = json.loads(line)
        metas.append(meta)
        print("{}: gtrex {} from {} (Python {}, Unicode {})".format(
            name, meta["version"], meta["file"], meta["python"], meta["unicode"]
        ))
    results: list[dict[str, Any]] = []
    documents = ["", ""]
    if args.claims:
        results = compare_streams(
            iter(left.stdout.readline, ""), iter(right.stdout.readline, "")
        )
    else:
        documents = [left.stdout.readline(), right.stdout.readline()]
    failed = [name for name, process in (("a", left), ("b", right)) if process.wait() != 0]
    if failed or (not args.claims and not all(documents)):
        print("root {} stopped with an error (see the message above)".format(
            " and ".join(failed) or "a or b"
        ))
        return 2
    if not args.claims:
        results = compare_snapshots(json.loads(documents[0]), json.loads(documents[1]))
    print(report(results, names=("a", "b")))
    unequal = differences(results)
    print()
    print("{} of {} sections differ.".format(len(unequal), len(results)))
    return 1 if unequal else 0


if __name__ == "__main__":
    raise SystemExit(main())
