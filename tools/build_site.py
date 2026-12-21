#!/usr/bin/env python3
"""RenderTruth static report-site builder.

Reads every measurement record JSON under results/ (recursively), normalises
heterogeneous record schemas, and writes a fully offline site into site/:

    site/index.html            all records, searchable / filterable / sortable
    site/experiment-<exp>.html one page per experiment (auto-filtered view)
    site/data.js               window.RT_DATA = [ ...normalised records... ]
    site/app.js                pure native JS viewer (no dependencies, no fetch)
    site/style.css             styling
    site/site_manifest.json    deterministic build manifest (counts, sources)

Why data.js instead of fetch(json): the site must work when opened directly from
disk with file://, where fetch()/XHR is blocked by browsers.

Usage:
    python tools/build_site.py [--results results] [--out site]

Import:
    from build_site import build
    stats = build("results", "site")

Only the Python standard library is used (no pandas, no third-party JS).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import html
import json
import math
import re
import sys
from pathlib import Path
from string import Template

if __package__:
    from .signal_rules import signal_rule
    from .rtcommon import nonfinite_json_path
else:
    from signal_rules import signal_rule
    from rtcommon import nonfinite_json_path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RESULTS = ROOT / "results"
DEFAULT_SITE = ROOT / "site"
MANIFEST_FILENAME = "site_manifest.json"
BLENDER_VSE_EXPERIMENT_URL = (
    "https://github.com/jokerjokerx/RenderTruth/blob/main/docs/experiments/blender-vse-fps.md"
)

# Immutable demo files: newer records with the same names may use different arithmetic.
_ARCHIVED_FPS_DIGESTS = {
    "677038b5479b4cff898f0c00e4b5610d19e85bf2c3fd057b9b7c0238f78f2a12",  # fps_true.json
    "b3961800cc5299dbc7132fb13571d9e7d15bd9dae8aee5e6071562e3b0713553",  # fps_fake.json
}

# ---------------------------------------------------------------------------
# schema-tolerant extraction helpers
# ---------------------------------------------------------------------------

# Known metric summaries for the three original experiments. Any experiment not
# listed here (hdr / audio / multigen / hwenc / subs / ...) or any record whose
# shape does not match still gets a generic scalar summary.
_KNOWN_SUMMARY = {
    "pseudo4k": [
        ("hi_deficit_vs_ref_db", "高频亏损（相对参考）", " dB"),
        ("hi_vs_low_db", "高频 / 低频", " dB"),
        ("hi_retention_vs_ref_db", "高频保留率", " dB"),
        ("crop_size", "FFT 尺寸", ""),
    ],
    "fps": [
        ("frames_decoded", "解码帧数", ""),
        ("unique_tokens", "唯一帧号", ""),
        ("effective_content_fps", "有效内容帧率", " fps"),
        ("repeat_token_ratio", "重复帧号比例", ""),
        ("pixel_duplicate_ratio", "近似静态帧对比例（辅助）", ""),
        ("missing_tokens", "缺失帧号", " 个"),
        ("non_monotonic_token_steps", "帧号倒退步数", ""),
    ],
    "color": [
        ("mean_dE2000_vs_ref", "平均 ΔE（参考）", ""),
        ("max_dE2000_vs_ref", "最大 ΔE（参考）", ""),
        ("mean_dE2000_vs_nominal", "平均 ΔE（名义）", ""),
        ("max_dE2000_vs_nominal", "最大 ΔE（名义）", ""),
        ("worst_patch", "最差色块", ""),
    ],
}


def _to_text(value) -> str:
    """Best-effort string for any JSON value."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except Exception:
        return str(value)


def _pick(*values):
    """First non-empty value (used to tolerate alternative field names)."""
    for v in values:
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        return v
    return None


def _truncate(text: str, limit: int = 96) -> str:
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _fmt_metric(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return f"{value:.6g}"
    if isinstance(value, (dict, list)):
        return _truncate(json.dumps(value, ensure_ascii=False, separators=(",", ":")), 64)
    return _truncate(str(value), 96)


def _parse_ts(value):
    """Parse ISO-8601 / epoch timestamps for sorting; None when unknown."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            f = float(value)
            if not math.isfinite(f):
                return None
            if abs(f) > 1e11:  # epoch milliseconds
                f /= 1000.0
            return f
        except Exception:
            return None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    try:
        numeric = float(s)
    except ValueError:
        pass
    else:
        return numeric if math.isfinite(numeric) else None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = _dt.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.timezone.utc)
    try:
        return dt.timestamp()
    except Exception:
        return None


def _triggered(value):
    """Interpret a signal value as True (triggered) / False / None (unknown)."""
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("true", "1", "yes", "triggered", "trigger", "fail", "failed", "bad"):
            return True
        if s in ("false", "0", "no", "untriggered", "not_triggered", "pass", "passed", "ok", "good"):
            return False
        return None
    if isinstance(value, dict):
        for key in ("triggered", "trigger", "is_triggered", "failed", "fail", "value", "result"):
            if key in value:
                got = _triggered(value[key])
                if got is not None:
                    return got
        return None
    return None


def _signal(name, value, experiment, metrics, *, meaning="raw"):
    """Keep the supplied value; interpret only explicitly scoped built-ins."""
    name = str(name)
    result = {"name": name, "value": value, "triggered": _triggered(value)}
    rule = signal_rule(experiment, "signals." + name, metrics)
    if rule == "informational":
        result.update(triggered=None, info_only=True, note="参考信息，不参与判定")
        return result
    if rule == "unavailable":
        result.update(triggered=None, note="缺少有效 VMAF 均值，未判定")
        return result
    # Explicit triggered/failed or passed/ok are already directional. Only a
    # raw Boolean (including serialized Boolean text) needs the built-in map.
    bool_like = isinstance(value, bool) or (isinstance(value, str) and
                 value.strip().lower() in ("true", "false", "yes", "no", "1", "0"))
    if meaning == "passed" and result["triggered"] is not None:
        result["triggered"] = not result["triggered"]
    elif bool_like and meaning == "raw" and rule == "positive":
        result["triggered"] = not result["triggered"]
    return result


def _signals_from(raw, experiment, metrics):
    """Normalise signals given as dict {name: bool} or list of objects."""
    out = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            out.append(_signal(key, value, experiment, metrics))
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                name = _pick(item.get("name"), item.get("key"), item.get("signal"), item.get("id"))
                if name is None:
                    name = _truncate(json.dumps(item, ensure_ascii=False, sort_keys=True), 48)
                if "triggered" in item:
                    value, meaning = item["triggered"], "triggered"
                elif "value" in item:
                    value, meaning = item["value"], "raw"
                elif "passed" in item or "pass" in item or "ok" in item:
                    value, meaning = item.get("passed", item.get("pass", item.get("ok"))), "passed"
                else:
                    out.append({"name": str(name), "value": item, "triggered": None})
                    continue
                out.append(_signal(name, value, experiment, metrics, meaning=meaning))
            else:
                out.append(_signal(item, item, experiment, metrics))
    return out


def _extract_signals(rec, metrics, experiment):
    candidates = []
    if isinstance(metrics, dict):
        candidates.append(metrics.get("signals"))
    candidates.append(rec.get("signals"))
    for cand in candidates:
        if cand in (None, {}, []):
            continue
        got = _signals_from(cand, experiment, metrics)
        if got:
            return got
    return []


def _summarize_metrics(experiment, metrics):
    """Return a list of [label, display_value] for the table row."""
    if not isinstance(metrics, dict):
        return []
    out = []
    used = set()
    for key, label, unit in _KNOWN_SUMMARY.get(experiment, []):
        if key not in metrics:
            continue
        value = metrics[key]
        if key == "missing_tokens" and isinstance(value, list):
            out.append([label, f"{len(value)}{unit}"])
            used.add(key)
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            out.append([label, _fmt_metric(value) + unit])
            used.add(key)
    if not out:
        # Generic fallback for unknown experiment schemas / renamed metrics.
        skip = {
            "signals", "probe", "patches", "missing_tokens", "tokens_first16",
            "bands_linear", "ref_bands_linear",
        }
        for key, value in metrics.items():
            if key in skip or key in used:
                continue
            if isinstance(value, (dict, list)):
                continue
            if isinstance(value, str) and (not value.strip() or len(value) > 120):
                continue
            out.append([str(key), _fmt_metric(value)])
            if len(out) >= 6:
                break
    return out


def _is_skipped(rec) -> bool:
    skipped = rec.get("skipped")
    if isinstance(skipped, bool):
        return skipped
    if isinstance(skipped, str):
        return skipped.strip().lower() not in ("", "false", "no", "0", "none")
    if skipped is not None and skipped != 0 and skipped != {} and skipped != []:
        return True
    for key in ("status", "result", "outcome", "state"):
        val = rec.get(key)
        if isinstance(val, str) and val.strip().lower() in (
            "skipped", "skip", "not_run", "not-run", "notrun", "not executed",
            "not_executed", "excluded",
        ):
            return True
    return False


def _is_record(obj, path: Path) -> bool:
    """Decide whether a parsed JSON object is a measurement record."""
    if not isinstance(obj, dict):
        return False
    name = path.name.lower()
    if name == MANIFEST_FILENAME or name.endswith("_manifest.json"):
        return False
    kind = str(obj.get("kind") or obj.get("type") or "").strip().lower()
    if kind in ("site_manifest", "manifest", "index", "metadata") or "manifest" in kind:
        return False
    has_experiment = "experiment" in obj
    has_metrics = "metrics" in obj
    has_schema = "schema" in obj
    if not (has_experiment or has_metrics or has_schema):
        return False
    if "records" in obj and not has_experiment and not has_metrics:
        return False
    if not (has_experiment or has_metrics):
        # schema-only object: only treat as a record if it clearly looks like one
        if not any(k in obj for k in ("id", "app", "captured_at")):
            return False
    return True


def _app_fields(rec):
    """app may be a string, a dict, or missing -> (name, version, params)."""
    app = rec.get("app")
    name = version = params = None
    if isinstance(app, dict):
        name = _pick(app.get("name"), app.get("app"), app.get("software"),
                     app.get("product"), app.get("title"))
        version = _pick(app.get("version"), app.get("ver"), app.get("release"),
                        app.get("build"))
        params = _pick(app.get("export_params"), app.get("params"), app.get("export"),
                       app.get("settings"), app.get("preset"))
    elif isinstance(app, str):
        name = app.strip()
    if not name:
        name = _pick(rec.get("app_name"), rec.get("software"), rec.get("appName"))
    if not version:
        version = _pick(rec.get("app_version"), rec.get("version"), rec.get("software_version"))
    if not params:
        params = _pick(rec.get("export_params"), rec.get("params"), rec.get("preset"))
    return (
        (_to_text(name).strip() or "未知软件"),
        _to_text(version).strip(),
        _to_text(params).strip(),
    )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
    except Exception:
        return ""
    return h.hexdigest()


def _normalize_record(rec, path: Path, results_root: Path) -> dict:
    app_name, app_version, export_params = _app_fields(rec)
    experiment = _pick(rec.get("experiment"), rec.get("exp"), rec.get("test"))
    experiment = _to_text(experiment).strip() or "unknown"

    captured_raw = _pick(rec.get("captured_at"), rec.get("timestamp"),
                         rec.get("recorded_at"), rec.get("date"))
    captured = _to_text(captured_raw).strip()
    ts = _parse_ts(rec.get("captured_at"))
    if ts is None:
        for key in ("timestamp", "recorded_at", "date"):
            if key in rec:
                ts = _parse_ts(rec.get(key))
                if ts is not None:
                    break

    rid_raw = _pick(rec.get("id"), rec.get("record_id"), rec.get("run_id"))
    rid = _to_text(rid_raw).strip() or path.stem

    metrics = rec.get("metrics")
    invalid = nonfinite_json_path(metrics) or nonfinite_json_path(rec.get("signals"), "signals")
    if invalid:
        # Project only: retain the old file and byte digest, but don't display
        # invalid numeric evidence as a passing signal or invalid JSON.
        metrics = json.loads(json.dumps(metrics), parse_constant=lambda _: None)
        raw_signals = json.loads(json.dumps(rec.get("signals")), parse_constant=lambda _: None)
        rec = {**rec, "signals": raw_signals}
    signals = _extract_signals(rec, metrics, experiment)
    if invalid:
        for signal in signals:
            signal["triggered"] = None
            signal.setdefault("note", "记录含非有限读数，未判定")
    skipped = _is_skipped(rec)
    if skipped or invalid:
        state = "unknown"
    else:
        triggered = [s.get("triggered") for s in signals if not s.get("info_only")]
        if any(t is True for t in triggered):
            state = "fail"
        elif triggered and all(t is False for t in triggered):
            state = "pass"
        else:
            state = "unknown"

    notes_raw = rec.get("notes") if rec.get("notes") is not None else rec.get("note")
    notes = _to_text(notes_raw).strip()
    measurement_error = f"存在非有限读数，未判定：{invalid}" if invalid else ""
    if measurement_error:
        notes = " · ".join(filter(None, (notes, measurement_error)))
    skip_reason = ""
    if skipped:
        skip_reason = _to_text(_pick(rec.get("skip_reason"), rec.get("skipped_reason"),
                                     rec.get("reason"))).strip()

    try:
        rel = path.resolve().relative_to(results_root.resolve()).as_posix()
    except Exception:
        rel = path.name

    return {
        "id": rid,
        "captured_at": captured,
        "ts": ts,
        "experiment": experiment,
        "experiment_page": "index.html",  # filled in by build()
        "app_name": app_name,
        "app_version": app_version,
        "export_params": export_params,
        "signals": signals,
        "signal_state": state,
        "skipped": skipped,
        "skip_reason": skip_reason,
        "summary": _summarize_metrics(experiment, metrics),
        "metrics": metrics,
        "notes": notes,
        **({"measurement_error": measurement_error} if measurement_error else {}),
        "source": rel,
        # Directory membership is evidence of a demo, never of a verified editor run.
        "in_demo_set": results_root.name == "demo" or rel.startswith("demo/"),
        "sha256": _sha256_file(path),
    }


def _load_records(results_dir):
    results_dir = Path(results_dir)
    records = []
    skipped = []
    errors = []
    if not results_dir.is_dir():
        errors.append({"file": str(results_dir), "error": "results directory not found"})
        return records, skipped, errors
    paths = sorted(results_dir.rglob("*.json"), key=lambda p: str(p).lower())
    for path in paths:
        try:
            rel = path.relative_to(results_dir).as_posix()
        except Exception:
            rel = path.name
        if path.name.lower() == MANIFEST_FILENAME:
            skipped.append(rel)
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            errors.append({"file": rel, "error": f"{type(exc).__name__}: {exc}"})
            continue
        if not _is_record(obj, path):
            skipped.append(rel)
            continue
        try:
            records.append(_normalize_record(obj, path, results_dir))
        except Exception as exc:
            errors.append({"file": rel, "error": f"{type(exc).__name__}: {exc}"})
    return records, skipped, errors


# ---------------------------------------------------------------------------
# ordering / naming
# ---------------------------------------------------------------------------

def _record_sort_key(r):
    ts = r.get("ts")
    if isinstance(ts, (int, float)) and math.isfinite(ts):
        ts_key = (0, -float(ts))
    else:
        ts_key = (1, 0.0)
    return (ts_key, r.get("experiment") or "", r.get("app_name") or "",
            r.get("app_version") or "", r.get("id") or "", r.get("source") or "")


def _slug_for(name, taken) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", str(name)).strip("-")[:48].strip("-") or "unknown"
    cand = base
    n = 2
    while cand in taken:
        cand = f"{base}-{n}"
        n += 1
    taken.add(cand)
    return cand


def _freq(values):
    out = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return {k: out[k] for k in sorted(out)}


# ---------------------------------------------------------------------------
# HTML rendering (server side, for the <noscript> static fallback and titles)
# ---------------------------------------------------------------------------

def _esc(value, quote: bool = True) -> str:
    return html.escape("" if value is None else _to_text(value), quote=quote)


def _signal_badge_text(r) -> str:
    st = r.get("signal_state")
    if st == "fail":
        return "FAIL · 有判据未通过"
    if st == "pass":
        return "PASS · 已测判据通过"
    if r.get("skipped"):
        return "未判定 · 已跳过"
    return "未判定"


def _badge_class(r) -> str:
    st = r.get("signal_state")
    if st == "fail":
        return "fail"
    if st == "pass":
        return "pass"
    return "unknown"


def _evidence_banner(records) -> str:
    """Summarize this HTML page's collection, not the user's live filter results."""
    total = len(records)
    demos = sum(r["in_demo_set"] for r in records)
    if not total:
        text = "暂无测量记录，不能据此评价编辑器的导出表现。"
    elif demos == total:
        text = (f"本页收录的 {total} 条记录全部来自示例集。它们演示测量方法，"
                "不能据此评价剪映、Premiere 或 DaVinci Resolve 的导出表现。")
    else:
        text = (f"本页收录 {total} 条记录：示例集 {demos} 条，其他来源 {total - demos} 条。"
                "其他来源不等于已验证的编辑器实测；请核对原始记录、软件版本及导出参数。")
    return ('<aside class="page-banner evidence-scope" aria-label="数据来源">'
            '<strong>数据来源</strong> · ' + text + '</aside>')


def _archived_fps_banner(records) -> str:
    if not any(r["sha256"] in _ARCHIVED_FPS_DIGESTS for r in records):
        return ""
    return ('<aside class="page-banner" aria-label="帧率存档读数">'
            '<strong>为什么帧率和复跑结果不同？</strong> '
            '两份 FFmpeg 合成对照按旧算法记录：原生 60 帧为 59.5 fps，30 帧补到 60 帧为 29.5 fps。'
            '旧算法计算有效帧率时漏计了首帧；存档保留原值。'
            '<br>运行 <code>python tools/fps_demo.py</code> 复跑带帧号的两秒对照：'
            '原生为 60 fps（0/119 对相邻帧重复），补帧为 30 fps（60/119 对重复）。'
            '存档和复跑都不是剪映实测。</aside>')


def _editor_experiment_banner() -> str:
    """Link separately to the editor experiment without changing the archive."""
    return ('<aside class="page-banner editor-experiment" aria-label="独立编辑器实验">'
            '<strong>独立编辑器实验</strong> · '
            '<a href="' + _esc(BLENDER_VSE_EXPERIMENT_URL) + '">'
            'Blender 4.3.2 VSE 后台导出对照</a>'
            '（GitHub，需联网）。两段合成素材经 Blender 本体导出，'
            '对比 60 fps 输出的不同帧号和重复位置。此实验不计入本页记录，'
            '也不是剪映实测。</aside>')


def _render_fallback_table(records, caption: str = "") -> str:
    """Fully escaped static table shown when JavaScript is disabled."""
    if not records:
        return '<p class="empty">暂无实测记录。</p>'
    e = _esc
    out = ['<div class="table-scroll"><table class="records fallback">']
    if caption:
        out.append("<caption>" + e(caption) + "</caption>")
    out.append(
        "<thead><tr>"
        "<th>时间</th><th>实验</th><th>软件 / 版本</th><th>导出参数</th>"
        "<th>关键指标摘要</th><th>信号</th><th>完整 metrics</th>"
        "</tr></thead><tbody>"
    )
    for r in records:
        out.append('<tr class="record-row">')
        out.append("<td>" + (e(r["captured_at"]) if r["captured_at"] else "—") + "</td>")
        out.append('<td><a class="exp-link" href="' + e(r.get("experiment_page") or "index.html")
                   + '">' + e(r["experiment"]) + "</a></td>")
        out.append('<td><div class="app-name">' + e(r["app_name"])
                   + '</div><div class="app-version">' + e(r["app_version"] or "—") + "</div>"
                   + '<span class="badge badge-unknown evidence-label">'
                   + ("示例集" if r["in_demo_set"] else "其他来源 · 待核对") + "</span></td>")
        out.append('<td><div class="params">'
                   + (e(r["export_params"]) if r["export_params"] else "—") + "</div></td>")
        out.append('<td><div class="metrics">')
        if r["summary"]:
            for pair in r["summary"]:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    out.append('<span class="metric"><span class="metric-label">'
                               + e(pair[0]) + '</span><span class="metric-value">'
                               + e(pair[1]) + "</span></span>")
        else:
            out.append("—")
        out.append("</div></td>")
        out.append('<td><span class="badge badge-' + _badge_class(r) + '">'
                   + e(_signal_badge_text(r)) + "</span></td>")
        try:
            metrics_text = json.dumps(r["metrics"], ensure_ascii=False, indent=2)
        except Exception:
            metrics_text = str(r["metrics"])
        reason = r.get("measurement_error")
        error_note = '<p class="detail-meta">' + e(reason) + '</p>' if reason else ""
        out.append('<td><details><summary>展开</summary><p class="detail-meta">来源文件：'
                   + e(r["source"]) + '</p>' + error_note + '<pre class="json">'
                   + e(metrics_text) + "</pre></details></td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


_SHELL_TEMPLATE = Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title</title>
<link rel="stylesheet" href="style.css">
</head>
<body data-experiment="$exp_attr">
<header class="site-header">
  <div class="brand">
    <h1><a href="index.html">RenderTruth 实测报告</a></h1>
    <p class="tagline">视频编辑器渲染真实性实验室 · 静态离线报告（file:// 可直接打开）</p>
  </div>
  <nav class="site-nav" aria-label="站点导航"><a href="index.html">全部记录</a></nav>
</header>
$banner
<main class="layout">
  <aside id="sidebar" class="sidebar" aria-label="筛选"></aside>
  <section class="content">
    <div id="stats" class="stats" aria-live="polite"></div>
    <div class="toolbar">
      <span id="result-summary" class="result-summary"></span>
      <label class="sort-label">排序
        <select id="sort">
          <option value="time_desc">时间（新→旧）</option>
          <option value="time_asc">时间（旧→新）</option>
          <option value="experiment">实验（名称）</option>
          <option value="app">软件（名称）</option>
        </select>
      </label>
    </div>
    <div id="table-wrap"></div>
    <noscript>
      <p class="noscript-note">浏览器禁用了脚本：下方是全部记录的静态表，筛选、搜索、排序不可用。</p>
      $fallback
    </noscript>
  </section>
</main>
<script src="data.js"></script>
<script src="app.js"></script>
</body>
</html>
""")


def _render_page(title: str, exp_attr: str = "", banner: str = "", fallback: str = "") -> str:
    return _SHELL_TEMPLATE.substitute(
        title=_esc(title),
        exp_attr=_esc(exp_attr),
        banner=banner,
        fallback=fallback,
    )


def _exp_banner(exp: str) -> str:
    hint = ""
    if exp == "fps":
        hint = ('<br>读数提示：先看带帧标素材的「重复帧号比例」。近似静态帧对比例仅作辅助：'
                '相邻灰度帧的平均绝对差小于 1 即计入，即使帧号不同也可能触发。')
    return ('<div class="page-banner">当前实验：<strong>' + _esc(exp)
            + '</strong> · <a href="index.html">查看全部记录</a>' + hint + '</div>')


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def _js_json_array(payload) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2026", "\\u2026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _data_js(records) -> str:
    return (
        "/* RenderTruth report data - generated by tools/build_site.py; do not edit by hand. */\n"
        "window.RT_DATA = " + _js_json_array(records) + ";\n"
    )


def _manifest_json(records, experiments, apps, versions, page_for, skipped, errors, names) -> str:
    manifest = {
        "schema": 1,
        "kind": "site_manifest",
        "generator": "tools/build_site.py",
        "record_count": len(records),
        "experiment_count": len(experiments),
        "app_count": len(apps),
        "version_count": len(versions),
        "experiments": experiments,
        "apps": apps,
        "versions": versions,
        "experiment_pages": page_for,
        "records": [
            {
                "id": r["id"],
                "experiment": r["experiment"],
                "source": r["source"],
                "sha256": r["sha256"],
            }
            for r in records
        ],
        "written_files": names,
        "skipped_json_files": skipped,
        "errors": errors,
    }
    return json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.read_text(encoding="utf-8") == text:
            return  # idempotent: keep mtime when content is unchanged
    except Exception:
        pass
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def build(results_dir=None, site_dir=None) -> dict:
    """Build the static report site; returns a stats dict.

    Parameters may be str or Path. Defaults resolve relative to this script's
    repository root (so calling build() from anywhere is safe).
    """
    results_path = Path(results_dir).resolve() if results_dir is not None else DEFAULT_RESULTS
    site_path = Path(site_dir).resolve() if site_dir is not None else DEFAULT_SITE

    records, skipped, errors = _load_records(results_path)
    records.sort(key=_record_sort_key)

    experiments = sorted({r["experiment"] for r in records})
    taken = set()
    page_for = {}
    for exp in experiments:
        page_for[exp] = "experiment-" + _slug_for(exp, taken) + ".html"
    for r in records:
        r["experiment_page"] = page_for.get(r["experiment"], "index.html")

    written = {}
    written["index.html"] = _render_page(
        "RenderTruth 实测报告", "",
        _evidence_banner(records) + _archived_fps_banner(records) + _editor_experiment_banner(),
        _render_fallback_table(records)
    )
    for exp in experiments:
        subset = [r for r in records if r["experiment"] == exp]
        written[page_for[exp]] = _render_page(
            "RenderTruth 实测报告 · " + exp,
            exp,
            _exp_banner(exp) + _evidence_banner(subset) + _archived_fps_banner(subset)
            + (_editor_experiment_banner() if exp == "fps" else ""),
            _render_fallback_table(subset),
        )
    written["data.js"] = _data_js(records)
    # app.js / style.css are data-independent source assets that live in the
    # repository's site/ directory. Copy them into the output so that building
    # to another --out directory still yields a complete standalone site.
    asset_src = site_path
    if not (asset_src / "app.js").is_file() or not (asset_src / "style.css").is_file():
        asset_src = DEFAULT_SITE
    written["app.js"] = (asset_src / "app.js").read_text(encoding="utf-8")
    written["style.css"] = (asset_src / "style.css").read_text(encoding="utf-8")

    site_path.mkdir(parents=True, exist_ok=True)
    for name in sorted(written):
        _write_text(site_path / name, written[name])

    # Remove stale experiment pages generated by an earlier build.
    for p in site_path.glob("experiment-*.html"):
        if p.name not in written:
            try:
                p.unlink()
            except Exception:
                pass

    exp_counts = _freq(r["experiment"] for r in records)
    apps = _freq(r["app_name"] for r in records)
    versions = _freq(r["app_version"] for r in records)
    written_names = sorted(list(written) + [MANIFEST_FILENAME])
    _write_text(
        site_path / MANIFEST_FILENAME,
        _manifest_json(records, exp_counts, apps, versions, page_for, skipped, errors, written_names),
    )

    return {
        "output_dir": str(site_path),
        "results_dir": str(results_path),
        "record_count": len(records),
        "experiment_count": len(experiments),
        "app_count": len(apps),
        "version_count": len(versions),
        "experiments": exp_counts,
        "apps": apps,
        "versions": versions,
        "experiment_pages": page_for,
        "written_files": written_names,
        "skipped_json_files": skipped,
        "errors": errors,
    }


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser(
        description="把 results/ 下所有实测记录 JSON 生成离线静态报告站到 site/"
    )
    parser.add_argument("--results", default=str(DEFAULT_RESULTS),
                        help="记录目录（默认 <repo>/results）")
    parser.add_argument("--out", default=str(DEFAULT_SITE),
                        help="输出目录（默认 <repo>/site）")
    args = parser.parse_args(argv)
    stats = build(args.results, args.out)
    print(
        "构建完成：记录 {} 条 | 实验 {} 个 | 软件 {} 款 | 版本 {} 个 | 跳过非记录 JSON {} 个 | 错误 {} 条".format(
            stats["record_count"],
            stats["experiment_count"],
            stats["app_count"],
            stats["version_count"],
            len(stats["skipped_json_files"]),
            len(stats["errors"]),
        )
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
