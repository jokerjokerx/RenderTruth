#!/usr/bin/env python3
"""RenderTruth version regression: compare one app's records across two versions.

Usage:
  python tools/regress.py --old OLD_DIR_OR_FILE --new NEW_DIR_OR_FILE \
      [--thresholds thresholds.json] [--min-pairs N] [--out report.json] [--json-only]

Reads every record JSON (schema=1) under OLD/NEW, pairs records by
(experiment, app.name, input identity, normalized export filename), then
compares scalar metrics (recursively) and `signals` booleans.

Verdict:
  * defect signal appears / pass signal lost => regression (kind=signal)
  * numeric |delta| over threshold          => suspected regression (kind=numeric)
  * metric present on only one side         => info (never a regression)
  * missing pair                            => unpaired (never a regression)
  * any regression                          => exit 1 (even below --min-pairs)
  * no regression, fewer than --min-pairs N => exit 3 (insufficient evidence)
  * otherwise                               => exit 0
  * unusable input / bad thresholds file    => exit 2

Thresholds JSON (all keys optional):
  {
    "default": {"abs": 0.1, "rel": 0.05},
    "metrics": {
      "mean_dE2000_vs_ref": {"abs": 2.0},
      "hi_retention_vs_ref_db": {"abs": 0.5, "rel": 0.02},
      "*.max_dE2000_*": 2.0
    },
    "ignore": ["probe", "patches[*].got_rgb"],
    "info":   ["patches[*].nominal_rgb"]
  }
A metric threshold may be a number (= absolute) or {"abs": x, "rel": y}.
When both abs and rel are given, BOTH must be exceeded to flag.
A metrics key may be a full metric path, a leaf name, or an fnmatch pattern.

Built-in name-class defaults (override in "metrics"):
  PSNR / dB metrics    -> abs 0.5
  dE / deltaE metrics  -> abs 2.0
Anything else falls back to "default" (abs 0.1 AND rel 5%) and is marked
"unthresholded": true in the report, because that default is not calibrated.

"ignore" drops paths from comparison; "info" compares elsewhere but never
gates (such paths are listed under the pair's "info" list).

Matching key: (experiment, app.name, input, export)
  input  = "sha:<sha256>" when the record has one, else "name:<basename>"
  export = "name:<normalized basename>"  (basenames are lower-cased)
A single fallback pass pairs leftover records by
(experiment, app.name, input basename, export basename) when that tuple is
unique on both sides and at least one input hash is missing. Different known
hashes stay unpaired; filename-only fallback pairs are marked match="fallback_names".
Duplicate keys on one side keep the latest record by captured_at/id and
list the skipped ones under "duplicates".
"""
from __future__ import annotations

import argparse
import datetime
import fnmatch
from itertools import chain
import json
import math
import re
import sys
import tempfile
from pathlib import Path

DEFAULT_THRESHOLD = {"abs": 0.1, "rel": 0.05}

# Only the documented built-in pass criteria are inverted. Plugin signals and
# arbitrary nested names retain the original defect-flag convention.
PASS_SIGNALS = {
    ("hwenc", "signals.actual_bitrate_within_10pct"),
    ("hwenc", "signals.vmaf_ge_90"),
    ("hwenc", "signals.psnr_avg_ge_35db"),
    ("subs", "signals.all_clear"),
}

DEFAULT_IGNORE_LEAVES = {
    "probe",
    "signals",
    "tokens_first16",
    "missing_tokens",
    "token_range",
    "got_rgb",
    "nominal_rgb",
    "ref_rgb",
    "dRGB_vs_nominal",
    "worst_patch",
}


class RegressError(Exception):
    """Fatal input or config problem -> exit code 2."""


# ------------------------- loading -------------------------

def iter_record_files(path: Path):
    if path.is_file():
        return [path]
    if path.is_dir():
        return sorted(p for p in path.rglob("*.json") if p.is_file())
    raise RegressError("path does not exist: %s" % path)


def validate_record(rec):
    if not isinstance(rec, dict):
        raise ValueError("not a JSON object")
    if rec.get("schema") != 1:
        raise ValueError("unsupported schema=%r" % (rec.get("schema"),))
    if not isinstance(rec.get("experiment"), str) or not rec["experiment"]:
        raise ValueError("missing experiment")
    app = rec.get("app")
    if not isinstance(app, dict) or not isinstance(app.get("name"), str) or not app["name"].strip():
        raise ValueError("missing app.name")
    if not isinstance(rec.get("metrics"), dict):
        raise ValueError("missing metrics")
    return rec


def load_records(path: Path):
    files = iter_record_files(path)
    records, skipped = [], []
    for f in files:
        try:
            rec = validate_record(json.loads(f.read_text(encoding="utf-8")))
        except Exception as exc:
            skipped.append({"file": str(f), "reason": str(exc)})
            continue
        records.append({"record": rec, "file": str(f)})
    if not records:
        raise RegressError("no usable schema=1 records under %s" % path)
    return records, skipped


def basename(value):
    if value is None:
        return ""
    return str(value).replace("\\", "/").strip().rsplit("/", 1)[-1].lower()


def input_basename(rec):
    inp = rec.get("input") if isinstance(rec.get("input"), dict) else {}
    return basename(inp.get("file"))


def export_basename(rec):
    exp = rec.get("export") if isinstance(rec.get("export"), dict) else {}
    return basename(exp.get("file"))


def input_selector(rec):
    inp = rec.get("input") if isinstance(rec.get("input"), dict) else {}
    sha = inp.get("sha256")
    if sha:
        return "sha:" + str(sha).lower()
    return "name:" + input_basename(rec)


def primary_key(rec):
    return (
        rec["experiment"].strip(),
        rec["app"]["name"].strip(),
        input_selector(rec),
        "name:" + export_basename(rec),
    )


def fallback_key(rec):
    return (
        rec["experiment"].strip(),
        rec["app"]["name"].strip(),
        input_basename(rec),
        export_basename(rec),
    )


def rec_sort_key(rec):
    return (str(rec.get("captured_at") or ""), str(rec.get("id") or ""))


def index_side(entries, side):
    """Group by primary key; keep the latest record per key."""
    by_key, duplicates = {}, []
    for entry in entries:
        rec = entry["record"]
        key = primary_key(rec)
        cand = {"record": rec, "file": entry["file"], "key": key}
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = cand
            continue
        newer = rec_sort_key(cand["record"]) > rec_sort_key(existing["record"])
        keep, drop = (cand, existing) if newer else (existing, cand)
        duplicates.append({
            "side": side,
            "key": list(key),
            "kept_file": keep["file"],
            "skipped_file": drop["file"],
            "reason": "duplicate key; kept record with newer captured_at/id",
        })
        by_key[key] = keep
    return by_key, duplicates


# ------------------------- matching -------------------------

def find_pairs(old_by, new_by):
    pairs, used_old, used_new = [], set(), set()

    for key in sorted(set(old_by) & set(new_by)):
        pairs.append({"old": old_by[key], "new": new_by[key], "match": "exact", "key": key})
        used_old.add(key)
        used_new.add(key)

    old_groups, new_groups = {}, {}
    for key, entry in old_by.items():
        if key not in used_old:
            old_groups.setdefault(fallback_key(entry["record"]), []).append((key, entry))
    for key, entry in new_by.items():
        if key not in used_new:
            new_groups.setdefault(fallback_key(entry["record"]), []).append((key, entry))

    for fk in sorted(set(old_groups) & set(new_groups)):
        og, ng = old_groups[fk], new_groups[fk]
        if len(og) == 1 and len(ng) == 1:
            okey, oentry = og[0]
            nkey, nentry = ng[0]
            # Equal known hashes already matched exactly. Conflicting hashes
            # prove these are different inputs, even when filenames agree.
            if okey[2].startswith("sha:") and nkey[2].startswith("sha:"):
                continue
            pairs.append({"old": oentry, "new": nentry, "match": "fallback_names", "key": okey})
            used_old.add(okey)
            used_new.add(nkey)

    return pairs, used_old, used_new


def unpaired_entry(entry, side):
    rec = entry["record"]
    return {
        "side": side,
        "experiment": rec["experiment"],
        "app": rec["app"]["name"],
        "version": rec["app"].get("version"),
        "input": input_selector(rec),
        "export": export_basename(rec),
        "file": entry["file"],
    }


# ------------------------- threshold config -------------------------

def normalize_threshold(raw, where):
    if isinstance(raw, bool):
        raise ValueError("%s: boolean is not a threshold" % where)
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val) or val < 0:
            raise ValueError("%s: threshold must be finite and >= 0" % where)
        return {"abs": val, "rel": None}
    if isinstance(raw, dict):
        out = {"abs": None, "rel": None}
        for k in ("abs", "rel"):
            if k in raw and raw[k] is not None:
                v = raw[k]
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise ValueError("%s.%s: must be a number" % (where, k))
                v = float(v)
                if not math.isfinite(v) or v < 0:
                    raise ValueError("%s.%s: must be finite and >= 0" % (where, k))
                out[k] = v
        if out["abs"] is None and out["rel"] is None:
            raise ValueError("%s: needs abs and/or rel" % where)
        return out
    raise ValueError("%s: expected number or object, got %s" % (where, type(raw).__name__))


def load_thresholds(path):
    cfg = {
        "default": dict(DEFAULT_THRESHOLD),
        "metrics": {},
        "ignore": [],
        "info": [],
        "file": None,
    }
    if not path:
        return cfg
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RegressError("cannot read thresholds file %s: %s" % (p, exc))
    if not isinstance(raw, dict):
        raise RegressError("thresholds file must be a JSON object")
    cfg["file"] = str(p)
    if "default" in raw:
        try:
            cfg["default"] = normalize_threshold(raw["default"], "default")
        except ValueError as exc:
            raise RegressError(str(exc))
    metrics = raw.get("metrics") or {}
    if not isinstance(metrics, dict):
        raise RegressError("thresholds.metrics must be an object")
    for name, t in metrics.items():
        try:
            cfg["metrics"][str(name)] = normalize_threshold(t, "metrics.%s" % name)
        except ValueError as exc:
            raise RegressError(str(exc))
    for k in ("ignore", "info"):
        vals = raw.get(k) or []
        if not isinstance(vals, list) or any(not isinstance(v, str) for v in vals):
            raise RegressError("thresholds.%s must be a list of strings" % k)
        cfg[k] = list(vals)
    return cfg


def leaf_name(path):
    return path.rsplit(".", 1)[-1].split("[", 1)[0]


def metric_name_class(leaf):
    low = leaf.lower()
    if "psnr" in low or re.search(r"(^|_)db(_|$)", low):
        return {"abs": 0.5, "rel": None}, "psnr_db"
    if "de2000" in low or re.search(r"(^|_)(de|deltae|delta_e)(_|$)", low):
        return {"abs": 2.0, "rel": None}, "delta_e"
    return None, None


def resolve_threshold(path, cfg):
    leaf = leaf_name(path)
    for pattern, thr in cfg["metrics"].items():
        if (
            pattern == path
            or pattern == leaf
            or fnmatch.fnmatchcase(path, pattern)
            or fnmatch.fnmatchcase(leaf, pattern)
        ):
            return {
                "abs": thr["abs"],
                "rel": thr["rel"],
                "source": "metrics",
                "matched": pattern,
                "unthresholded": False,
            }
    by_name, cls = metric_name_class(leaf)
    if by_name is not None:
        return {
            "abs": by_name["abs"],
            "rel": by_name["rel"],
            "source": "name_class",
            "matched": cls,
            "unthresholded": False,
        }
    d = cfg["default"]
    return {
        "abs": d["abs"],
        "rel": d["rel"],
        "source": "default",
        "matched": "default",
        "unthresholded": True,
    }


def threshold_crossed(abs_delta, rel, thr):
    abs_over = thr["abs"] is not None and abs_delta > thr["abs"]
    rel_over = thr["rel"] is not None and rel is not None and rel > thr["rel"]
    if thr["abs"] is not None and thr["rel"] is not None:
        return abs_over and rel_over
    if thr["abs"] is not None:
        return abs_over
    if thr["rel"] is not None:
        return rel_over
    return False


# ------------------------- traversal -------------------------

def is_ignored(path, cfg):
    leaf = leaf_name(path)
    if leaf in DEFAULT_IGNORE_LEAVES:
        return True
    parts = re.split(r"[.\[\]]+", path)
    if "probe" in parts:
        return True
    for pat in cfg["ignore"]:
        if fnmatch.fnmatchcase(path, pat) or fnmatch.fnmatchcase(leaf, pat):
            return True
    return False



def is_info_only(path, cfg):
    leaf = leaf_name(path)
    for pat in cfg["info"]:
        if fnmatch.fnmatchcase(path, pat) or fnmatch.fnmatchcase(leaf, pat):
            return True
    return False


def walk_numbers(obj, path=""):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        val = float(obj)
        if math.isfinite(val):
            yield path, val
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not path and k == "signals":
                continue
            p = "%s.%s" % (path, k) if path else str(k)
            yield from walk_numbers(v, p)
        return
    if isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_numbers(v, "%s[%d]" % (path, i))


def walk_signals(obj, path="signals"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = "%s.%s" % (path, k)
            if isinstance(v, bool):
                yield p, v
            elif isinstance(v, dict):
                yield from walk_signals(v, p)


def collect_signals(record):
    metrics = record["metrics"]
    flags = dict(walk_signals(metrics.get("signals")))
    # Older hwenc records serialized an unavailable mean as a False flag.
    if record["experiment"] == "hwenc" and "signals.vmaf_ge_90" in flags:
        vmaf = metrics.get("vmaf")
        mean = vmaf.get("mean") if isinstance(vmaf, dict) else None
        if type(mean) not in (int, float) or not math.isfinite(mean):
            del flags["signals.vmaf_ge_90"]
    return flags


def collect_numbers(metrics, cfg, experiment=None):
    # FPS run coordinates are location evidence, not aligned quality measurements.
    if experiment == "fps" and "repeat_token_runs" in metrics:
        metrics = {k: v for k, v in metrics.items() if k != "repeat_token_runs"}
    out = {}
    for path, val in walk_numbers(metrics):
        if is_ignored(path, cfg):
            continue
        out[path] = val
    return out


# ------------------------- comparison -------------------------

def compare_numeric(path, oldv, newv, thr):
    delta = newv - oldv
    abs_delta = abs(delta)
    rel = abs_delta / abs(oldv) if oldv != 0 else None
    triggered = threshold_crossed(abs_delta, rel, thr)
    return {
        "kind": "numeric",
        "path": path,
        "old": round(oldv, 6),
        "new": round(newv, 6),
        "delta": round(delta, 6),
        "abs_delta": round(abs_delta, 6),
        "rel": round(rel, 6) if rel is not None else None,
        "rel_undefined": rel is None and abs_delta > 0,
        "threshold": dict(thr),
        "status": "regression" if triggered else "ok",
        "suspected": bool(triggered),
    }


def compare_pair(pair, cfg):
    old_rec = pair["old"]["record"]
    new_rec = pair["new"]["record"]
    old_metrics, new_metrics = old_rec["metrics"], new_rec["metrics"]

    old_nums = collect_numbers(old_metrics, cfg, old_rec["experiment"])
    new_nums = collect_numbers(new_metrics, cfg, new_rec["experiment"])

    results, info, regressions = [], [], []
    for path in sorted(set(old_nums) | set(new_nums)):
        if is_info_only(path, cfg):
            info.append({"kind": "info", "path": path, "note": "configured as info; not gated"})
            continue
        if path not in old_nums or path not in new_nums:
            info.append({
                "kind": "info",
                "path": path,
                "note": "only in new" if path in new_nums else "only in old",
            })
            continue
        thr = resolve_threshold(path, cfg)
        res = compare_numeric(path, old_nums[path], new_nums[path], thr)
        results.append(res)
        if res["status"] == "regression":
            regressions.append(res)

    old_sigs = collect_signals(old_rec)
    new_sigs = collect_signals(new_rec)

    signals = []
    for path in sorted(set(old_sigs) | set(new_sigs)):
        if path not in old_sigs or path not in new_sigs:
            note = "signal only in new" if path in new_sigs else "signal only in old"
            signals.append({
                "kind": "signal",
                "path": path,
                "old": old_sigs.get(path),
                "new": new_sigs.get(path),
                "delta": None,
                "rel": None,
                "threshold": None,
                "status": "info_only_new" if path in new_sigs else "info_only_old",
                "suspected": False,
            })
            info.append({"kind": "info", "path": path, "note": note})
            continue
        o, n = old_sigs[path], new_sigs[path]
        key = (old_rec["experiment"], path)
        if o == n:
            status = "ok"
        elif key == ("subs", "signals.reference_used"):
            status = "info"
            info.append({"kind": "info", "path": path, "note": "reference usage changed"})
        else:
            # Preserve the raw old/new values in the report.
            bad_value = key not in PASS_SIGNALS
            status = "regression" if n == bad_value else "improved"
        entry = {
            "kind": "signal",
            "path": path,
            "old": o,
            "new": n,
            "delta": None,
            "rel": None,
            "threshold": None,
            "status": status,
            "suspected": False,
        }
        signals.append(entry)
        if status == "regression":
            regressions.append(entry)

    warnings = []
    if pair["match"] == "fallback_names":
        warnings.append("matched by fallback_names (input/export basenames), not by sha")

    key = pair["key"]
    return {
        "key": {
            "experiment": key[0],
            "app": key[1],
            "input": key[2],
            "export": key[3],
        },
        "old": {
            "id": old_rec.get("id"),
            "version": old_rec["app"].get("version"),
            "export_params": old_rec["app"].get("export_params"),
            "captured_at": old_rec.get("captured_at"),
            "file": pair["old"]["file"],
        },
        "new": {
            "id": new_rec.get("id"),
            "version": new_rec["app"].get("version"),
            "export_params": new_rec["app"].get("export_params"),
            "captured_at": new_rec.get("captured_at"),
            "file": pair["new"]["file"],
        },
        "match": pair["match"],
        "warnings": warnings,
        "results": results,
        "signals": signals,
        "info": info,
        "regressions": regressions,
        "status": "regression" if regressions else "ok",
    }


# ------------------------- human table -------------------------

def fnum(v):
    if v is None:
        return "-"
    return "%g" % round(float(v), 6)


def frel(v):
    if v is None:
        return "-"
    return "%.2f%%" % (v * 100.0)


def rule_text(thr):
    if thr is None:
        return "-"
    parts = []
    if thr.get("abs") is not None:
        parts.append("abs>%g" % thr["abs"])
    if thr.get("rel") is not None:
        parts.append("rel>%g%%" % (thr["rel"] * 100.0))
    text = "&".join(parts) if parts else "-"
    if thr.get("unthresholded"):
        text += " [unthresholded]"
    return text


def pad(s, width):
    s = str(s)
    return s + " " * max(0, width - len(s))


def print_table(report):
    lines = []
    lines.append("RenderTruth version regression")
    lines.append("  old: %s" % report["old"])
    lines.append("  new: %s" % report["new"])
    s = report["summary"]
    lines.append(
        "  pairs: %d  unpaired: %d  regressions: %d  verdict: %s"
        % (s["paired"], s["unpaired"], s["regressions"], s["verdict"].upper())
    )
    if s.get("min_pairs", 0) > s["paired"]:
        lines.append("  Coverage: %d of %d required pairs; check unpaired records, source hashes,"
                     " and export filenames." % (s["paired"], s["min_pairs"]))
    thr_file = report["thresholds"]["file"]
    lines.append("  thresholds: %s" % (thr_file if thr_file else "built-in defaults only (no file)"))
    lines.append("")

    if not report["pairs"]:
        lines.append("(no comparable pairs)")

    for idx, p in enumerate(report["pairs"], 1):
        k = p["key"]
        lines.append("[%d] %s | %s | %s -> %s | match=%s" % (
            idx, k["experiment"], k["app"], p["old"]["version"], p["new"]["version"], p["match"]))
        lines.append("  " + pad("STATUS", 11) + pad("KIND", 8) + pad("METRIC / SIGNAL", 34)
                     + pad("OLD", 12) + pad("NEW", 12)
                     + pad("DELTA", 12) + pad("REL", 10) + "RULE")
        for r in p["results"] + p["signals"]:
            if r["kind"] == "signal":
                delta, o, n = "-", str(r["old"]), str(r["new"])
            else:
                delta, o, n = fnum(r["delta"]), fnum(r["old"]), fnum(r["new"])
            lines.append(
                "  " + pad(r["status"].upper(), 11) + pad(r["kind"], 8)
                + pad(r["path"], 34) + pad(o, 12) + pad(n, 12)
                + pad(delta, 12) + pad(frel(r["rel"]), 10) + rule_text(r["threshold"]))
        for note in p["info"]:
            lines.append("    info: %s (%s)" % (note["path"], note["note"]))
        for w in p["warnings"]:
            lines.append("    warning: %s" % w)
        lines.append("")

    if report["unpaired"]:
        lines.append("Unpaired (not comparable, not counted as regression):")
        for u in report["unpaired"]:
            lines.append("  side=%s %s | %s %s | input=%s | export=%s | %s" % (
                u["side"], u["experiment"], u["app"], u["version"],
                u["input"], u["export"], u["file"]))
        lines.append("")

    if report["regressions"]:
        lines.append("Regressions:")
        for r in report["regressions"]:
            if r["kind"] == "signal":
                lines.append("  SIGNAL     %s | %s %s -> %s | %s: %s -> %s" % (
                    r["experiment"], r["app"], r["old_version"], r["new_version"],
                    r["path"], r["old"], r["new"]))
            else:
                lines.append("  NUMERIC*   %s | %s %s -> %s | %s: %s -> %s (delta %s, rel %s, %s)" % (
                    r["experiment"], r["app"], r["old_version"], r["new_version"],
                    r["path"], fnum(r["old"]), fnum(r["new"]), fnum(r["delta"]),
                    frel(r["rel"]), rule_text(r["threshold"])))
        lines.append("  * numeric = suspected regression against threshold")
    elif s["verdict"] == "insufficient_pairs":
        lines.append("Insufficient paired records for a passing verdict.")
    else:
        lines.append("No regression detected.")

    if report["info"]["skipped_files"]:
        lines.append("")
        lines.append("Skipped files:")
        for sf in report["info"]["skipped_files"]:
            lines.append("  %s: %s" % (sf["file"], sf["reason"]))
    if report["duplicates"]:
        lines.append("")
        lines.append("Duplicate records (older one skipped):")
        for d in report["duplicates"]:
            lines.append("  side=%s %s: %s" % (d["side"], d["skipped_file"], d["reason"]))

    return "\n".join(lines)


# ------------------------- report -------------------------

def build_report(old_arg, new_arg, cfg, old_count, new_count, skipped, duplicates, pairs, unpaired):
    pair_reports = [compare_pair(p, cfg) for p in pairs]
    flat = []
    for pr in pair_reports:
        for r in pr["regressions"]:
            item = {
                "experiment": pr["key"]["experiment"],
                "app": pr["key"]["app"],
                "old_version": pr["old"]["version"],
                "new_version": pr["new"]["version"],
                "old_id": pr["old"]["id"],
                "new_id": pr["new"]["id"],
            }
            item.update(r)
            flat.append(item)
    sig = sum(1 for r in flat if r.get("kind") == "signal")
    return {
        "schema": 1,
        "tool": "tools/regress.py",
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "old": str(old_arg),
        "new": str(new_arg),
        "thresholds": {
            "file": cfg["file"],
            "default": cfg["default"],
            "metrics": cfg["metrics"],
            "ignore": cfg["ignore"],
            "info": cfg["info"],
        },
        "summary": {
            "old_valid_records": old_count,
            "new_valid_records": new_count,
            "paired": len(pair_reports),
            "unpaired": len(unpaired),
            "pairs_with_regression": sum(1 for p in pair_reports if p["status"] == "regression"),
            "regressions": len(flat),
            "signal_regressions": sig,
            "numeric_regressions": len(flat) - sig,
            "verdict": "regression" if flat else "ok",
        },
        "pairs": pair_reports,
        "unpaired": unpaired,
        "regressions": flat,
        "duplicates": duplicates,
        "info": {"skipped_files": skipped},
    }


def report_destination(out, old, new, thresholds, entries):
    """Keep output separate from explicit inputs and recursively discovered JSON."""
    named = Path(out)
    target = named.resolve()
    if target.exists() and not target.is_file():
        raise RegressError("report destination is not a regular file: %s" % out)
    for value in (old, new, thresholds):
        if value is None:
            continue
        source = Path(value).resolve()
        if source == target or (source.is_file() and target.is_file() and source.samefile(target)):
            raise RegressError("report destination is also an input: %s" % value)
        if source.is_dir():
            # Check the filename seen by the scanner as well as the final target.
            for path in (named.parent.resolve() / named.name, target):
                if path.suffix.lower() == ".json" and source in path.parents:
                    raise RegressError("place the JSON report outside input directory %s" % source)
    if target.is_file():
        # A scanned record may be a file link to a shared baseline outside the tree.
        for entry in entries:
            if target.samefile(entry["file"]):
                raise RegressError("report destination is a scanned input: %s" % entry["file"])
    return target


def write_report(path, report):
    """Replace a report only after writing and closing its complete JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".rendertruth-", suffix=".tmp", delete=False) as file:
            temp_path = Path(file.name)
            json.dump(report, file, ensure_ascii=False, indent=2)
        if path.exists():
            temp_path.chmod(path.stat().st_mode & 0o777)
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="RenderTruth version regression diff")
    ap.add_argument("--old", required=True, help="old record directory or single JSON file")
    ap.add_argument("--new", required=True, help="new record directory or single JSON file")
    ap.add_argument("--thresholds", default=None, help="threshold JSON (see module docstring)")
    ap.add_argument("--min-pairs", type=int, default=0, metavar="N",
                    help="require at least N paired records to pass (default: 0); "
                         "exit 3 if too few and no regression was found")
    ap.add_argument("--out", default=None, help="write the report outside scanned JSON directories;"
                    " must not overwrite an input or thresholds file")
    ap.add_argument("--json-only", action="store_true", help="print JSON to stdout instead of the table")
    args = ap.parse_args(argv)
    if args.min_pairs < 0:
        ap.error("--min-pairs must be >= 0")

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    try:
        cfg = load_thresholds(args.thresholds)
        old_records, old_skipped = load_records(Path(args.old))
        new_records, new_skipped = load_records(Path(args.new))
        old_by, old_dups = index_side(old_records, "old")
        new_by, new_dups = index_side(new_records, "new")
        pairs, used_old, used_new = find_pairs(old_by, new_by)
        unpaired = []
        for key, entry in old_by.items():
            if key not in used_old:
                unpaired.append(unpaired_entry(entry, "old"))
        for key, entry in new_by.items():
            if key not in used_new:
                unpaired.append(unpaired_entry(entry, "new"))
        unpaired.sort(key=lambda u: (u["side"], u["experiment"], u["app"], u["input"], u["export"]))
        report = build_report(
            args.old, args.new, cfg,
            len(old_records), len(new_records),
            old_skipped + new_skipped,
            old_dups + new_dups,
            pairs, unpaired,
        )
    except RegressError as exc:
        print("regress.py: error: %s" % exc, file=sys.stderr)
        return 2

    summary = report["summary"]
    if args.min_pairs:
        summary["min_pairs"] = args.min_pairs
        if not summary["regressions"] and summary["paired"] < args.min_pairs:
            summary["verdict"] = "insufficient_pairs"

    if args.out:
        try:
            out = report_destination(args.out, args.old, args.new, args.thresholds,
                                     chain(old_records, new_records, old_skipped, new_skipped))
            write_report(out, report)
        except (RegressError, OSError, RuntimeError) as exc:
            print("regress.py: error: --out %s: %s" % (args.out, exc), file=sys.stderr)
            return 2

    if args.json_only:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(print_table(report))

    return {"ok": 0, "regression": 1, "insufficient_pairs": 3}[summary["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
