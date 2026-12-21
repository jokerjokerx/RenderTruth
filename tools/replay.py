#!/usr/bin/env python3
"""Recompute the measured numeric and Boolean fields of one local record."""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path, PureWindowsPath
import sys

from plugins import analyzer_experiments, invoke_analyzer, load_analyzer
from rtcommon import sha256_file
from verify_all import HEX64, compare_metrics, declared_reference, validate_record


def local_file(path: Path | None) -> Path | None:
    try:
        resolved = path.resolve(strict=True) if path is not None else None
        if resolved is not None and resolved.is_file():
            return resolved
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def role_identities(files, expected):
    actual, states = {}, {}
    for role, path in files.items():
        digest = expected[role]
        if path is None:
            states[role] = "missing"
        elif not isinstance(digest, str) or not HEX64.fullmatch(digest):
            states[role] = "unknown"
        else:
            if path not in actual:
                try:
                    actual[path] = sha256_file(path)
                except OSError:
                    actual[path] = None
            states[role] = ("unknown" if actual[path] is None else
                            "original" if actual[path] == digest.lower() else "different")
    return states


def validate_reference(rec):
    """Do not silently turn a malformed reference declaration into an input alias."""
    def is_path(value):
        return isinstance(value, str) and bool(value.strip()) and "\0" not in value

    top = rec.get("ref")
    if top is not None and not is_path(top):
        raise ValueError("record.ref must be a non-empty path string or null")

    legacy = rec["metrics"].get("reference")
    if top is None:
        if isinstance(legacy, list):
            raise ValueError("metrics.reference cannot be a list of possible references")
        if isinstance(legacy, str) and not is_path(legacy):
            raise ValueError("metrics.reference must be a non-empty path string")
        if isinstance(legacy, dict):
            for key in ("path", "video", "file"):
                value = legacy.get(key)
                if value is not None and not is_path(value):
                    raise ValueError(f"metrics.reference.{key} must be a non-empty path string or null")

    declared, source = declared_reference(rec)
    digests = {"ref_sha256": rec.get("ref_sha256")}
    if source != "record.ref" and isinstance(legacy, dict):
        digests["metrics.reference.sha256"] = legacy.get("sha256")
    for field, digest in digests.items():
        if digest is not None and (not isinstance(digest, str) or not HEX64.fullmatch(digest)):
            raise ValueError(f"{field} must contain 64 hexadecimal digits or null")
        if digest is not None and declared is None:
            raise ValueError(f"{field} requires a reference path")


def replay(rec, input_path, export_path, ref_path):
    output = {"record_id": rec["id"], "experiment": rec["experiment"], "compared": 0}
    ref_value, ref_source = declared_reference(rec)
    output["reference_source"] = ref_source
    if ref_value is None and ref_path is not None:
        return 2, {**output, "status": "error", "reason": "record uses its input as reference; omit --ref"}

    candidates = {"input": input_path, "export": export_path}
    expected = {role: rec[role]["sha256"] for role in candidates}
    # A declared file that the record identifies as its own input/export may
    # reuse that role's digest. Comparing name parts is case-sensitive and
    # portable; a supplied path alone never establishes a historical alias.
    alias = "input" if ref_value is None else next(
        (role for role in candidates
         if PureWindowsPath(rec[role]["file"]).parts == PureWindowsPath(ref_value).parts),
        None,
    )
    metadata = rec["metrics"].get("reference")
    digest = rec.get("ref_sha256")
    if digest is None and ref_source != "record.ref" and isinstance(metadata, dict):
        digest = metadata.get("sha256")
    expected["reference"] = expected.get(alias) if digest is None else digest
    candidates["reference"] = ref_path if ref_path is not None else candidates.get(alias)
    files = {role: local_file(path) for role, path in candidates.items()}
    output["evidence"] = role_identities(files, expected)
    if any(state != "original" for state in output["evidence"].values()):
        reason = "selected files do not all match the recorded evidence"
        if candidates["reference"] is None:
            reason = "record has a separate reference; supply its local file with --ref"
        return 3, {**output, "status": "unverified", "reason": reason}

    experiment = rec["experiment"]
    if experiment not in analyzer_experiments():
        return 3, {**output, "status": "unverified", "reason": "experiment has no analyzer"}

    uncovered = []
    try:
        with redirect_stdout(sys.stderr):
            fn = load_analyzer(experiment)
            fresh = invoke_analyzer(fn, str(files["export"]), str(files["reference"]),
                                    explicit_reference=ref_value is not None, legacy_aliases=True)
        if not isinstance(fresh, dict):
            raise ValueError("analyzer did not return a metrics object")
        output["evidence"] = role_identities(files, expected)
        if any(state != "original" for state in output["evidence"].values()):
            return 3, {**output, "status": "unverified", "reason": "evidence changed during replay"}
        compared, mismatches = compare_metrics(rec["metrics"], fresh, missing=uncovered)
    except Exception as exc:
        return 3, {**output, "status": "unverified", "reason": f"{type(exc).__name__}: {exc}"}

    output.update(compared=compared, mismatch_count=len(mismatches), mismatches=mismatches[:20],
                  uncovered_count=len(uncovered), uncovered=uncovered[:20])
    if mismatches:
        return 1, {**output, "status": "mismatch"}
    if uncovered or not compared:
        return 3, {**output, "status": "unverified",
                   "reason": "replay did not cover all recorded numeric/Boolean fields"}
    return 0, {**output, "status": "match"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="record.py JSON to verify, never overwritten")
    parser.add_argument("--input", required=True, type=Path, help="local copy of the recorded input")
    parser.add_argument("--export", required=True, type=Path, help="local copy of the recorded export")
    parser.add_argument("--ref", type=Path, help="local copy of a separately recorded reference")
    args = parser.parse_args(argv)
    try:
        path = local_file(args.record)
        if path is None:
            raise ValueError("record must be a readable local file")
        rec = json.loads(path.read_text(encoding="utf-8"))
        errors, _ = validate_record(rec)
        if errors:
            raise ValueError("; ".join(errors))
        validate_reference(rec)
    except (OSError, ValueError) as exc:
        code, result = 2, {"status": "error", "reason": str(exc)}
    else:
        code, result = replay(rec, args.input, args.export, args.ref)

    # The JSON stays UTF-8 when piped or redirected on Windows.
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
