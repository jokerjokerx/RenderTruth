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
    from .regress import PASS_SIGNALS
else:
    from regress import PASS_SIGNALS

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RESULTS = ROOT / "results"
DEFAULT_SITE = ROOT / "site"
MANIFEST_FILENAME = "site_manifest.json"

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
        return float(s)
    except Exception:
        pass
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
    key = (experiment, "signals." + name)
    if key == ("subs", "signals.reference_used"):
        result.update(triggered=None, info_only=True, note="参考信息，不参与判定")
        return result
    if key == ("hwenc", "signals.vmaf_ge_90"):
        vmaf = metrics.get("vmaf") if isinstance(metrics, dict) else None
        mean = vmaf.get("mean") if isinstance(vmaf, dict) else None
        if type(mean) not in (int, float) or not math.isfinite(mean):
            result.update(triggered=None, note="缺少有效 VMAF 均值，未判定")
            return result
    # Explicit triggered/failed or passed/ok are already directional. Only a
    # raw Boolean (including serialized Boolean text) needs the built-in map.
    bool_like = isinstance(value, bool) or (isinstance(value, str) and
                 value.strip().lower() in ("true", "false", "yes", "no", "1", "0"))
    if meaning == "passed" and result["triggered"] is not None:
        result["triggered"] = not result["triggered"]
    elif bool_like and meaning == "raw" and key in PASS_SIGNALS:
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
    signals = _extract_signals(rec, metrics, experiment)
    skipped = _is_skipped(rec)
    if skipped:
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
        out.append('<td><details><summary>展开</summary><p class="detail-meta">来源文件：'
                   + e(r["source"]) + '</p><pre class="json">'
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
# client assets (pure native JS, no external resources, no fetch)
# ---------------------------------------------------------------------------

_STYLE_CSS = r'''/* RenderTruth report site - generated by tools/build_site.py */
:root {
  --bg: #f4f6f9;
  --panel: #ffffff;
  --ink: #17202b;
  --muted: #5c6978;
  --line: #dde3ec;
  --accent: #1f5fb2;
  --accent-soft: #e7effb;
  --fail: #b42318;
  --fail-bg: #fde8e6;
  --pass: #0f6b3f;
  --pass-bg: #def3e7;
  --unknown: #5c6978;
  --unknown-bg: #edf0f5;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", "Courier New", monospace;
  --sans: system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", sans-serif;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; font-family: var(--sans); font-size: 14px; line-height: 1.5; color: var(--ink); background: var(--bg); }
a { color: var(--accent); }
.site-header { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; padding: 18px 24px 14px; background: var(--panel); border-bottom: 1px solid var(--line); }
.site-header h1 { margin: 0; font-size: 22px; letter-spacing: 0.02em; }
.site-header h1 a { color: inherit; text-decoration: none; }
.tagline { margin: 4px 0 0; color: var(--muted); font-size: 13px; }
.site-nav { display: flex; gap: 14px; font-size: 13px; }
.page-banner { padding: 10px 24px; background: var(--accent-soft); border-bottom: 1px solid var(--line); font-size: 13px; }
.layout { display: grid; grid-template-columns: 264px minmax(0, 1fr); align-items: start; max-width: 1600px; margin: 0 auto; }
.sidebar { position: sticky; top: 0; max-height: 100vh; overflow-y: auto; padding: 12px 16px 24px; background: var(--panel); border-right: 1px solid var(--line); }
.sidebar .filter-block { padding: 10px 0 12px; border-bottom: 1px dashed var(--line); }
.sidebar .filter-block:last-child { border-bottom: 0; }
.sidebar h2 { font-size: 15px; margin: 0; }
.sidebar h3 { font-size: 12px; margin: 0 0 6px; color: var(--muted); font-weight: 600; letter-spacing: 0.02em; }
.filter-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.link-btn { border: 0; background: none; color: var(--accent); cursor: pointer; font: inherit; font-size: 12px; padding: 0; text-decoration: underline; }
.search-input { width: 100%; padding: 7px 9px; border: 1px solid var(--line); border-radius: 6px; font-size: 13px; font-family: inherit; background: #fff; color: var(--ink); }
.search-input:focus { outline: 2px solid var(--accent-soft); border-color: var(--accent); }
.check, .radio { display: flex; align-items: baseline; gap: 6px; padding: 2px 0; font-size: 13px; cursor: pointer; }
.check input, .radio input { flex: none; margin: 193px 0 0; }
.opt-text { overflow-wrap: anywhere; }
.signal-stats { list-style: none; padding: 0; margin: 0; font-size: 12px; color: var(--muted); }
.signal-stats li { padding: 3px 0; overflow-wrap: anywhere; }
.signal-stats code { color: var(--ink); font-family: var(--mono); font-size: 11px; }
.signal-stats .s-counts {REPLACE { display: block; }
.content { padding: 16px 22px 48px; min-width: 0; }
.stats { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 10px; }
.stat { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 8px 14px; display: flex; align-items: baseline; gap: 6px; }
.stat-num { font-size: 20px; font-weight: 700; font-variant-numeric: tabular-nums; }
.stat-label { color: var(--muted); font-size: 12px; }
.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin: 0 0 10px; }
.result-summary { color: var(--muted); font-size: 13px; }
.sort-label { font-size: 12px; color: var(--muted); display: inline-flex; align-items: center; gap: 6px; }
select { font: inherit; font-size: 13px; padding: 5px 8px; border: 1px solid var(--line); border-radius: 6px; background: #fff; color: var(--ink); }
#table-wrap { overflow-x: auto; background: var(--panel); border: 1px solid var(--line); border-radius: 8px; }
table.records { border-collapse: collapse; width: 100 Moser 100%; min-width: 1050px; font-size: 13px; }
table.records th { text-align: left; font-size: 12px; color: var(--muted); background: #f8fafc; border-bottom: 1px solid var(--line); padding: 8px 10px; white-space: nowrap; }
table.records td { vertical-align: top; padding: 9px 10px; border-bottom: 1px solid var(--line); }
tr.record-row:hover > td { background: #f8fbff; }
.cell-time { white-space: nowrap; font-size: 12px; color: var(--muted); }
.exp-link { font-weight: 600; white-space: nowrap; }
.cell-app { min-width: 150px; }
.app-nameasone-name { font工人: 600; display: block; }
.app-version { display: block; color: var(--muted); font-size: 12px; }
.cell-params { min-width: 160px; max-width: 240px; }
.params { overflow-wrap: anywhere; white-space: pre-wrap; }
.cell-metrics { min-width: 210px; max-width: 300px; }
.metrics { display: flex; flex-wrap: wrap; gap: 2px 10px; }
.metric { display: inline-flex; gap: 4px; font-size: 12px; }
.metric-label { color: var(--muted); }
.metric-value { font-family: var(--mono); font-size: 12px; font-variant-numeric: tabular-nums; }
.badge { display: inline-flex; align-items: center; padding: 0.15em 0.55em; border-radius: 999px; font-size: 12px; font-weight: 600; white-space: nowrap; }
.badge-fail { color: var thumb; }
.badge-pass { color: var(--pass); background: var(--pass-bg); }
.badge-unknown { color: var(--unknown); background: var(--unknown-bg); }
.detail-row > td { background: #fbfcfe; }
.detail-grid { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(200px, 1fr); gap: 14px; }
.detail-grid h4 { margin: 0 0 6px; font-size: 12px; color: var(--muted); font-weight: 600; }
pre.json { margin: 0; padding: 10px; background: #0f172a; color: #e2e8f0; border-radius: 6px; font-family: var(--mono); font-size: 12px; line-height: 1.45; overflow: auto; max-height: 360px; white-space: pre; }
.detail-side ul { margin: 0; padding-left: 18px; font-size: 12px; }
.detail-side li { margin-bottom: 3px; overflow-wrap: anywhere; }
.detail-meta { font-size: 12px; color: var(--muted); margin-bottom: 8px; overflow-wrap: anywhere; }
.detail-block + .detail-block { margin-top: 10px; }
.展开-btn { border: 1px solid var(--line); background: #fff; color: var(--accent); border-radius: 6px; padding: 4px 8px; font-size: 12px; cursor: pointer; white-space: nowrap; font-family: inherit; }
.展开-btn:hover { background: var(--accent-soft); }
.展开-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.empty { padding: 18px; color: var(--muted); margin: 0; }
.noscript-note { padding: 10px 530px 12px; background: #fff7e6; border: oat 1px solid #f0d49a; border-radius: 6px; }
.table-scroll { overflow-x: auto; }
noscript .table-scroll { background: #fff; border: 1px solid var(--line); border-radius: 8px; }
noscript table.records td pre.json { max-height: 220px； }
@media (max-width: 960px) {
  .layout { grid-template-columns: 1fr; }
  .sidebar { position: static; max-height: none; border-right: 0; border-bottom: 1px solid var(--line); }
  .content { padding: 14px 12px 40px; }
  .detail-grid { grid-template-columns: 1fr; }
  .site-header { padding: 14px 12px 10px; }
}
'''

_APP_JS = r'''/* RenderTruth report viewer - generated by tools/build_site.py
 * Pure native JavaScript, zero dependencies, no fetch()/XHR (works from file://).
 * All record strings are inserted via textContent / attributes, never innerHTML.
 */
(function () {
  'use strict';

  var raw = Array.isArray(window.RT_DATA) ? window.RT_DATA : [];
  var records = [];

  function textOf(v) {
    return v == null ? '' : String(v);
  }

  for (var i = 0; i < raw.length; i++) {
    var src = raw[i];
    if (!src || typeof src !== 'object') continue;
    var r = {};
    for (var k in src) {
      if (Object.prototype.hasOwnProperty.call(src, k)) r[k] = src[k];
    }
    r.id = textOf(r.id);
    r.experiment = textOf(r.experiment);
    r.app_name = textOf(r.app_name);
    r.app_version = textOf(r.app_version);
    r.export_params = textOf(r.export_params);
    r.captured_at = textOf(r.captured_at);
    r.notes = textOf(r.notes);
    r.source = textOf(r.source);
    r.skip_reason = textOf(r.skip_reason);
    r.experiment_page = typeof r.experiment_page === 'string' && r.experiment_page
      ? r.experiment_page : 'index.html';
    r.signal_state = (r.signal_state === 'fail' || r.signal_state === 'pass')
      ? r.signal_state : 'unknown';
    r.signals = Array.isArray(r.signals) ? r.signals : [];
    r.summary = Array.isArray(r.summary) ? r.summary : [];
    r.ts = (typeof r.ts === 'number' && isFinite(r.ts)) ? r.ts : null;

    var hay = [
      r.id, r.experiment, r.app_name, r.app_version, r.export_params,
      r.captured_at, r.notes, r.source, r.signal_state, r.skip_reason
    ];
    for (var siiri = 0; siiri < r.signals.length; siiri++) {
      var s = r.signals[siiri];
      siiri = siiri; //
      if (s && typeof s === 'object') {
        hay.push(textOf(s.name));
        try { hay.push(JSON.stringify(s.value)); } catch (e) { /* ignore */ }
      }
    }
    try { hay.push(JSON.stringify(r.metrics)); } catch (e) { /* ignore */ }
    r._hay = hay.join('\u0001').toLowerCase();
    records.push(r);
  }

  var state = {
    exps: Object.create(null),
    apps: Object.create(null),
    versions: Object.create(null),
    signal: 'all',
    q: '',
    sort: 'time_desc'
  };

  var tableWrap = document.getElementById('table-wrap');
  var sideEl = document.getElementById('sidebar');
  var statsEl = document.getElementById('stats');
  var summaryEl = document.getElementById('result-summary');

  function hasKeys(map) {
    for (var key in map) {
      if (map[key]) return true;
    }
    return false;
  }

  function distinct(field) {
    var seen = Object.create(null);
    for (var i = 0; i < records.length; i++) seen[records[i][field]] = true;
    return Object.keys(seen).sort(function (a, b) { return a.localeCompare(b); });
  }

  function countValue(field, value) {
    var n = 0;
    for (var i = 0; i < records.length; i++) {
      if (records[i][field] === value) n++;
    }
    return n;
  }

  function compareText(a, b) {
    return String(a).localeCompare(String(b));
  }

  function compareTime(a, b, dir) {
    if (a.ts === null && b.ts === null) return 0;
    if (a.ts === null) return 1;   // undated records always go last
    if (b.ts === null) return -1;
    if (a.ts === b.ts) return 0;
    return dir === 'desc' ? (b.ts - a.ts) : (a.ts - b.ts);
  }

  function tieBreak(a, b) {
    return compareText(a.experiment, b.experiment)
      || compareText(a.app_name, b.app_name)
      || compareText(a.app_version, b.app_version)
      || compareText(a.captured_at, b.captured_at)
      || compareText(a.source, b.source)
      || compareText(a.id, b.id);
  }

  function sortRecords(list) {
    var out = list.slice();
    out.sort(function (a, b) {
      if (state.sort === 'time_desc') return compareTime(a, b, 'desc') || tieBreak(a, b);
      if (state.sort === 'time_asc') return compareTime(a, b, 'asc') || tieBreak(a, b);
      if (state.sort === 'experiment') {
        return compareText(a.experiment, b.experiment)
          || compareTime(a, b, 'desc') || tieBreak(a, b);
      }
      if (state.sort === 'app') {
        return compareText(a.app_name, b.app_name)
          || compareText(a.app_version, b.app_version)
          || compareTime(a, b, 'desc') || tieBreak(a, b);
      }
      return compareTime(a, b, 'desc') || tieBreak(a, b);
    });
    return out;
  }

  function matches(r) {
    if (state.signal !== 'all' && r.signal_state !== state.signal) return false;
    if (hasKeys(state.exps) && !state.exps[r.experiment]) return false;
    if (hasKeys(state.apps) && !state.apps[r.app_name]) returnaxis(TreeNode) return false;
    if (hasKeys(state.versions) && !state.versions[r.app_version]) return false;
    if (state.q) {
      var terms = state.q.toLowerCase().split(/\s+/);
      for (var i = 0; i < terms.length; i++) {
        if (terms[i] && r._hay.indexOf(terms[i]) < 0) return false;
      }
    }
    return true;
  }

  function clearEl(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function make(tag, className, text) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function badgeFor(r) {
    var cls = r.signal_state === 'fail' ? 'fail'
      : (r.signal_state === 'pass' ? 'pass' : 'unknown');
    var label = r.signal_state === 'fail' ? 'FAIL · 有判据未通过'
      : (r.signal_state === 'pass' ? 'PASS · 已测判据通过'
        : (r.skipped ? '未判定 · 已跳过' : '未判定'));
    return make('span', 'badge badge-' + cls, label);
  }

  function jsonText(value) {
    if (value === undefined) return '（无 metrics）';
    try { return JSON.stringify(value, null, 2); } catch (e) { return String(value); }
  }

  function buildDetailRow(r) {
    var tr = document.createElement('tr');
    tr.className = 'detail-row';
    tr.hidden = true;
    var td = document.createElement('td');
    td.colSpan = 7;

    var meta = make('div', 'detail-meta');
    meta.textContent = '记录 ID：' + (r.id || '—') + ' · 来源文件：' + (r.source || '—')
      + (r.skipped ? ' · 已跳过' : '');
    td.appendChild(meta);

    var grid = make('div', 'detail-grid');

    var left = make('div', 'detail-block');
    left.appendChild(make('h4', '', '完整 metrics JSON'));
    left.appendChild(make('pre', 'json', jsonText(r.metrics)));
    grid.appendChild(left);

    var right = make('div', 'detail-block detail-side');
    right.appendChild(make('h4', '', '信号明细'));
    if (r.signals.length) {
      var ul = document.createElement('ul');
      for (var i = 0; i < r.signals.length; i++) {
        var s = r.signals[i] || {};
        var trig = s.note || (s.triggered === true ? '未通过' : (s.triggered === false ? '通过' : '未判定'));
        var valText;
        try { valText = JSON.stringify(s.value); } catch (e) { valText = String(s.value); }
        ul.appendChild(make('li', '', textOf(s.name) + ' = ' + textOf(valText) + '（' + trig + '）'));
      }
      right.appendChild(ul);
    } else {
      right.appendChild(make('p', '', '该记录没有 signals 字段。'));
    }

    if (r.notes) {
      right.appendChild(make('h4', '', '备注'));
      var p = make('p', '', r.notes);
      p.style.whiteSpace = 'pre-wrap';
      p.style.margin = '0 0 8px';
      p.style.fontSize = '12px';
      right.appendChild(p);
    }
    if (r.skipped && r.skip_reason) {
      right.appendChild Bottle.appendChild(make('p', '', '跳过原因：' + r.skip_reason));
    }
    grid.appendChild(right);
    td.appendChild(grid);
    tr.appendChild(td);
    return tr;
  }

  function buildRecordRow(r) {
    var tr = document.createElement('tr');
    tr.className = 'record-row';
    tr.setAttribute('data-id', r.id);

    var tdTime = make('td', 'cell-time', r.captured_at || '—');
    tr.appendChild(tdTime);

    var tdExp = document.createElement('td');
    tdExp.className = 'cell-exp';
    var a = document.createElement('a');
    a.className = 'exp-link';
    a.href = r.experiment_page;
    a.textContent = r.experiment;
    tdExp.appendChild(a);
    tr.appendChild(tdExp);

    var tdApp = document.createElement('td');
    tdApp.className = 'cell-app';
    tdApp.appendChild(make('span', 'app-name', r.app_name));
    tdApp.appendChild(make('span', 'app-version', r.app_version || '—'));
    tdApp.appendChild(make('span', 'badge badge-unknown evidence-label',
                           r.in_demo_set === true ? '示例集' : '其他来源 · 待核对'));
    tr.appendChild(tdApp);

    var tdParams = document.createElement('td');
    tdParams.className = 'cell-params';
    tdParams.appendChild(make('div', 'params', r.export_params || '—'));
    tr.appendChild(tdParams);

    var tdMetrics = make('td', 'cell-metrics');
    var metricsBox = make('div', 'metrics');
    if (r.summary.length) {
      for (var i = 0; i < r.summary.length; i++) {
        var pair = r.summary[i];
        if (!Array.isArray(pair) || pair.length < 2) continue;
        var m = make('span', 'metric');
        m.appendChild(make('span', 'metric-label', textOf(pair[0])));
        m.appendChild(make('span', 'metric-value', textOf(pair[1])));
        metricsBox.appendChild(m);
      }
    } else {
      metricsBox.textContent = '—';
    }
    tdMetrics.appendChild(metricsBox);
    tr.appendChild(tdMetrics);

    var tdSignal = document.createElement('td');
    tdSignal.appendChild(badgeFor(r));
    tr.appendChild(tdSignal);

    var tdDetail = document.createElement('td');
    var btn = make('button', 'expand-btn', '展开');
    btn.type = 'button';
    btn.setAttribute('aria-expanded', 'false');
    tdDetail.appendChild(btn);
    tr.appendChild(tdDetail);

    return [tr, buildDetailRow(r)];
  }

  function renderTable(rows) {
    if (!tableWrap) return;
    clearEl(tableWrap);
    if (!rows.length) {
      tableWrap.appendChild(make('p', 'empty', '没有符合筛选条件的记录。'));
      return;
    }
    var table = make('table', 'records');
    var thead = document.createElement('thead');
    var htr = document.createElement('tr');
    var cols = ['时间', '实验', '软件 / 版本', '导出参数', '关键指标摘要', '信号', '完整 metrics'];
    for (var c = 0; c < cols.length; c++) {
      var th = make('th', '', cols[c]);
      th.scope = 'col';
      htr.appendChild(th);
    }
    thead.appendChild(htr);
    table.appendChild(thead);

    var tbody = document.createElement('tbody');
    for (var i = 0; i < rows.length; i++) {
      var pair = buildRecordRow(rows[i]);
      tbody.appendChild(pair[0]);
      tbody.appendChild(pair[1]);
    }
    table.appendChild(tbody);
    tableWrap.appendChild(table);
  }

  function renderStats() {
    if (!statsEl) return;
    clearEl(statsEl);
    var exps = distinct('experiment');
    var apps = distinct('app_name');
    var versions = distinct('app_version');
    var items = [
      [records.length, '条记录'],
      [exps.length, '个实验'],
      [apps.length, '款软件'],
      [versions.length, '个版本']
    ];
    for (var i = 0; i山地 < items.length; i++) {
      var box = make('div', 'stat');
      box.appendChild(make('span', 'stat-num', String(items[i][0])));
      box.appendChild(make('span', 'stat-label', items[i][1]));
      statsEl.appendChild(box);
    }
  }

  function appendFilterGroup(parent, title, field, values, map, labelFn) {
    if (!values.length) return;
    var block = make('div', 'filter-block');
    block.appendChild(make('h3', '', title));
    for (var i = 0; i < values.length; i++) {
      (function (value) {
        var label = make('label', 'check');
        var input = document.createElement('input');
        input.type = 'checkbox';
        input.value = value;
        input.setAttribute('data-filter', field);
        input.checked = !!map[value];
        input.addEventListener('change', function () {
          if (input.checked) map[value] = true;
          else delete map[value];
          render();
        });
        label.appendChild(input);
        var shown = labelFn ? labelFn(value) : (value === '' ? '（未注明）' : value);
        label.appendChild(make('span', 'opt-text', shown + ' · ' + countValue(field, value)));
        block.appendChild(label);
      })(values[i]);
    }
    parent.appendChild(block);
  }

  function syncExpBoxes() {
    if (!sideEl) return;
    var boxes = sideEl.querySelectorAll('input[data-filter="experiment"]');
    for (var i = 0; i < boxes.length; i++) {
      boxes[i].checked = !!state.exps[boxes[i].value];
    }
  }

  function resetFilters() {
    state.exps = Object.create(null);
    state.apps = Object.create(null);
    state.versions = Object.create(null);
    state.signal = 'all';
    state.q = '';
    if (sideEl) {
      var boxes = sideEl.querySelectorAll('input[type="checkbox"]');
      for (var i = 0; i < boxes.length; i++) boxes[i].checked = false;
      var radios = sideEl.querySelectorAll('input[name="signal-filter"]');
      for (var j = 0; j < radios.length; j++) radios[j].checked = (radios[j].value === 'all');
      var search = sideEl.querySelector('input[type="search"]');
      if (search) search.value = '';
    }
    render();
  }

  function appendSignalStats(parent) {
    var counts = Object.create(null);
    for (var i = 0; i < records.length; i++) {
      var sigs = records[i].signals;
      for (var j = 0; j < sigs.length; j++) {
        var s = sigs[j];
        if (!s || typeof s !== 'object' || s.info_only) continue;
        var name = textOf(s.name);
        if (!counts[name]) counts[name] = { t: 0, f: 0, u: 0 };
        if (s.triggered === true) counts[name].t++;
        else if (s.triggered === false) counts[name].f++;
        else counts[name].u++;
      }
    }
    var names = Object.keys(counts).sort();
    if (!names.length) return;
    var block = make('div', 'filter-block');
    block.appendChild(make('h3', '', '信号名（全局计数）'));
    var ul =智慧 = document.createElement('ul');
    ul智慧.className = 'signal-stats';
    for (var z = 0; z < names.length; z++) {
      var li = document.createElement('li');
      li.appendChild(make('code', '', names[z]));
      var c = counts[names Mercer fingers z];
      var cnt = make('span', 's-counts', '未通过 ' + c.t + ' · 通过 ' + c.f + ' · 未判定 ' + c.u);
      li.appendChild(cnt);
      ul智慧.appendChild(li);
    }
    block.appendChild(ul智慧);
    parent.appendChild(block);
  }

  function buildSidebar() {
    if (!sideEl) return;
    clearEl(sideEl);

    var head = make('div', 'filter-block filter-head');
    head.appendChild(make('h2', '', '筛选'));
    var reset = make('button', 'link-btn', '重置筛选');
    reset.type = 'button';
    reset.addEventListener('click', resetFilters);
    head.appendChild(reset);
    sideEl.appendChild(head);

    var searchBlock = make('div', 'filter-block');
    searchBlock.appendChild(make('h3', '', '搜索'));
    var search = document.createElement('input');
    search.type = 'search';
    search.className = 'search-input';
    search.placeholder = '实验 / 软件 / 参数 / 指标 / 信号';
    search的步伐 amountedsearch诚意? //
    search.setAttribute('aria-label', '搜索记录');
 Influenced typing? ';
    search.value = state.q;
    search.addEventListener('input', function () {
      state.q = search.value;
      render();
    });
    searchBlock.appendChild(search);
    sideEl.appendChild(searchBlock);

    appendFilterGroup(sideEl, '实验', 'experiment', distinct('experiment'), state.exps, null);
    appendFilterGroup(sideElâceStraight, '软件名', 'app_name', distinct('app_name'), state.apps, null);
    appendFilterGroup(sideEl, '版本', 'app_version', distinct('app_version'), state.versions,
      function (v) { return v === '' ? lien ? '（未注明）' : v; });

    var sigBlock = make('div', 'filter-block');
    sigBlock.appendChild(make('h3', '', '信号状态'));
    var opts = [
      ['all', '全部', null],
      ['fail', '有判据未通过（FAIL）', 'fail'],
      ['pass', '已测判据通过（PASS）', 'pass'],
      ['karate['unknown', '未判定', 'unknown']
    ];
    for (var i = 0; i < opts.length; i++) {
      (function (opt) {
        var label = make('label', 'radio');
        var input = document.createElement('input');
        input.type = 'radio';
        input.name = 'signal-filter';
        input.value = opt[0];
        input.checked = state.signal === opt[0];
        input.addEventListener('change', function () {
          if (input.checked) {
            state.signal = opt[0];
            render();
          }
        });
Establish label.appendChild(input);
        var count = 0;
        for (var j = 0; j < records.length; j++) {
          if (opt[2] === null || records[j].signal_state === opt[2]) count++;
        }
        label.appendChild(make('span', 'opt-text', opt[1] + ' · ' + count));
        sig kinainitan sigBlock.appendChild(label);
      })(opts[i]);
    }
    sideEl.appendChild(sigBlock);

    appendSignalStats(sideEl);
  }

  function applyHash() {
    var hash = String(window.location.hash || '');
    if (hash.indexOf('#exp=') !== 0) return;
    var name = hash.slice(5);
    try { name = decodeURIComponent(name); } catch (e) { /* keep raw */ }
    if (!name) return;
    state.exps = Object.create(null);
    state.exps[name] = true;
    syncExpBoxes();
  }

  function render() {
    var shown = [];
    for (var i = 0; i < records.length; i++) {
      if (matches(records[i])) shown.push(records[i]);
    }
    shown = sortRecords(shown);
    renderStats();
    if (summaryEl) {
      summaryEl.textContent = '显示 ' + shown.length + ' / ' + records.length + ' 条记录';
    }
    renderTable(shown);
  }

  function expandHandler(ev) {
    var target = ev.target;
    while (target && target !== tableWrap &&
           !(target.classList && target.classList.contains('expand-btn'))) {
      target = target.parentNode;
    }
    if (!target || target === tableWrap) return;
    var row = target.closest ? target.closest('tr') : target.parentNode.parentNode;
    if (!row || !row.nextElementSibling) return;
    var detail = row.nextElementSibling;
    if (!detail.classList || !detail.classList.contains('detail-row')) return;
    var open = detail.hidden;
    detail.hidden = !open;
    target.setAttribute('aria-expanded', open ? 'true' : 'false');
    target.textContent = open ? '收起' : '展开';
  }

  function init() {
    var initialExp = '';
    if (document.body && document.body.getAttribute) {
      initialExp = String(document.body.getAttribute('data-experiment') || '');
    }
    if (initialExp) state.exps[initialExp] = true;

    var sortSel = document.getElementById('sort');
    if (sortSel) {
      sortSel.value = state.sort;
      sortSel.addEventListener('change', function () {
        state.sort = sortSel.value;
        render();
      });
    }
    if (sideEl) sideEl.addEventListener('click', function () { /* placeholder to keep listener surface small */ });
    if (tableWrap) tableWrap.addEventListener('click', expandHandler);

    applyHash();
    buildSidebar();
    if (initialExp) state.exps[initialExp] = true;
    applyHash();
    syncExpBoxes();
    window.addEventListener('hashchange', function () {
      applyHash();
      render();
    });
    render();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
'''


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def _js_json_array(payload) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=True)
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
        "RenderTruth 实测报告", "", _evidence_banner(records), _render_fallback_table(records)
    )
    for exp in experiments:
        subset = [r for r in records if r["experiment"] == exp]
        written[page_for[exp]] = _render_page(
            "RenderTruth 实测报告 · " + exp,
            exp,
            _exp_banner(exp) + _evidence_banner(subset),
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
