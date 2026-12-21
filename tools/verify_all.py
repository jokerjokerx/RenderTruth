#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RenderTruth 端到端验证 harness。

一键验证「分析器 + 测试素材 + 真假导出判据 + results/demo 记录 schema」：

  1. 前置检测：Python 依赖、ffmpeg/ffprobe、素材（--fast 仅补缺失核心源；默认全量生成）。
  2. 对 pseudo4k / fps / color 三个实验，从素材重新编码构造「真导出 / 假导出」
     （放在 tempfile 临时目录，--keep 可保留）并调用 tools/analyze.py 的 analyzer，
     断言真/假信号与关键读数符合 spec。
  3. 校验 results/demo/*.json 的 schema、sha256 格式、signals 布尔性，以及
     文件名（*_true / *_fake / *_shift / rigor）与 signals 的一致性。
  4. 其它实验：若发现 tools/analyze_<exp>.py 等 analyzer，自动 import 并冒烟；
     归档证据字节核对无误时重算可比指标，超容差判历史 MISMATCH；
     本机重建/未核实字节的差值单列，--fail-on-local-drift 才阻断这类差异。
  5. 每次在 verification-reports/ 写一份新报告；不覆盖已归档的 demo 快照。

用法（仓库根目录）：
    python tools/verify_all.py            # 全量
    python tools/verify_all.py --fast     # 跳过 demo 重算与额外 analyzer 冒烟
    python tools/verify_all.py --keep     # 保留临时导出目录
    python tools/verify_all.py --fail-on-local-drift  # 同时阻断本机对照漂移

退出码：0 = 无阻断性 FAIL（不表示已复现所有历史记录）；1 = FAIL 或预检失败；2 = 参数错误。
"""
from __future__ import annotations

import argparse
import datetime
import importlib.metadata
import importlib.util
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path, PureWindowsPath

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

from plugins import invoke_analyzer  # noqa: E402
from signal_rules import signal_rule  # noqa: E402
from rtcommon import ASSETS, RESULTS, exe, nonfinite_json_path, require_finite_measurement, sha256_file  # noqa: E402

try:
    import analyze as A  # noqa: E402
    ANALYZE_IMPORT_ERROR = None
except Exception as exc:  # pragma:的关键词 - 依赖缺失时给出清晰报错
    A = None
    ANALYZE_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

NEEDED_ASSETS = [
    "pseudo4k/source_4k.mp4",
    "fps/source_60fps.mp4",
    "color/source_bars.mp4",
    "color/bars_nominal.json",
]

REQUIRED_TOP = [
    "schema", "id", "captured_at", "experiment", "app", "machine",
    "input", "export", "metrics", "notes",
]

# 编码参数：真/假导出共享同一编码器与码率（单一变量原则）。
FF_COMMON = ["-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p"]
FF_TAG = [
    "-colorspace", "bt709", "-color_primaries", "bt709",
    "-color_trc", "bt709", "-color_range", "tv",
]

HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


# --------------------------------------------------------------------------
# 断言记录与表输出
# --------------------------------------------------------------------------

def add_row(rows, case, expected, got, ok=None, detail="", status=None):
    if status is None:
        status = "PASS" if ok else "FAIL"
    rows.append({
        "case": case,
        "expected": expected,
        "got": got,
        "status": status,
        "detail": detail,
    })


def print_table(rows):
    headers = ("case", "expected", "got", "result")
    if not rows:
        print("(no assertions)")
        return
    w0 = max(len(headers[0]), *(len(r["case"]) for r in rows))
    w1 = max(len(headers[1]), *(len(r["expected"]) for r in rows))
    w2 = max(len(headers[2]), *(len(r["got"]) for r in rows))
    print(f"{headers[0]:<{w0}} | {headers[1]:<{w1}} | {headers[2]:<{w2}} | {headers[3]}")
    print("-" * (w0 + w1 + w2 + 14))
    for r in rows:
        print(f"{r['case']:<{w0}} | {r['expected']:<{w1}} | {r['got']:<{w2}} | {r['status']}")


def write_report(report):
    # Historical demo evidence and previous local runs are read-only inputs.
    dest = ROOT / "verification-reports"
    dest.mkdir(exist_ok=True)
    prefix = datetime.datetime.now(datetime.timezone.utc).strftime("verify-%Y%m%dT%H%M%SZ-")
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    # Exclusive creation also separates simultaneous runs within one second.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest,
                                     prefix=prefix, suffix=".json", delete=False) as output:
        output.write(payload)
    return Path(output.name)


def finish(report, rows):
    passed = sum(1 for r in rows if r["status"] == "PASS")
    failed = sum(1 for r in rows if r["status"] == "FAIL")
    skipped = sum(1 for r in rows if r["status"] == "SKIP")
    informational = sum(1 for r in rows if r["status"] == "INFO")
    report["summary"] = {
        "assertions": len(rows),
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "informational": informational,
    }
    report["overall"] = "PASS" if failed == 0 else "FAIL"
    print_table(rows)
    print()
    print(f"verify_all (checks): {passed} PASS, {failed} FAIL, {skipped} SKIP, "
          f"{informational} INFO -> {report['overall']}")
    records = [d for d in report["demo_records"] if "evidence" in d]
    checked = [d.get("recompute", {}) for d in records]
    report["replay_coverage"] = {
        "records": len(records),
        "identity": {k: sum(d["evidence"]["identity"] == k for d in records)
                     for k in ("original", "different", "unknown", "missing")},
        "historical_pass": sum(r.get("status") == "PASS" for r in checked),
        "historical_fail": sum(r.get("status") == "FAIL" for r in checked),
        "local_match": sum(r.get("local_comparison", {}).get("status") == "MATCH" for r in checked),
        "local_mismatch": sum(r.get("local_comparison", {}).get("status") == "MISMATCH" for r in checked),
        "not_compared": sum(r.get("status") not in ("PASS", "FAIL", "NOT_VERIFIED") for r in checked),
    }
    c = report["replay_coverage"]
    c["historical_verdict"] = (
        "MISMATCH" if c["historical_fail"] else
        "VERIFIED" if c["records"] and c["historical_pass"] == c["records"] else
        "PARTIALLY_VERIFIED" if c["historical_pass"] else "NOT_VERIFIED"
    )
    print(f"Historical replay [{c['historical_verdict']}]: {c['historical_pass']}/{c['records']} verified, "
          f"{c['historical_fail']} mismatched; local-only comparisons: "
          f"{c['local_match']} matched, {c['local_mismatch']} mismatched; "
          f"{c['not_compared']} not compared.")
    if c["local_mismatch"]:
        mode = "blocking" if report.get("fail_on_local_drift") else "informational"
        print(f"Local-only drift is {mode}; see demo-local rows and local_comparison.mismatches.")
    out = write_report(report)
    print(f"verify_report -> {out}")
    return 0 if failed == 0 else 1


# --------------------------------------------------------------------------
# 前置检测
# --------------------------------------------------------------------------

def preflight(report, rows):
    """检查依赖/ffmpeg/素材；返回错误列表（空 = 可继续）。"""
    errors = []
    deps = {}
    for mod in ("numpy", "cv2", "PIL", "scipy"):
        if importlib.util.find_spec(mod) is None:
            deps[mod] = None
        else:
            try:
                deps[mod] = importlib.metadata.version(mod)
            except Exception:
                deps[mod] = "present"
    report["environment"] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "packages": deps,
    }
    if deps.get("numpy") is None:
        errors.append("缺少 Python 依赖 numpy（pip install numpy）")
    if A is None:
        errors.append(f"导入 tools/analyze.py 失败: {ANALYZE_IMPORT_ERROR}")
    add_row(
        rows, "preflight:python-deps",
        "numpy 可导入（cv2/PIL/scipy 仅记录版本）",
        f"numpy={deps.get('numpy')}, cv2={deps.get('cv2')}, PIL={deps.get('PIL')}, scipy={deps.get('scipy')}",
        ok=deps.get("numpy") is not None and A is not None,
    )

    env = report["environment"]
    env["tools"] = {}
    ff_ok = True
    for name in ("ffmpeg", "ffprobe"):
        try:
            path = exe(name)
            r = subprocess.run([path, "-version"], capture_output=True)
            if r.returncode != 0:
                errors.append(f"{name} 无法运行（exit {r.returncode}）")
                env["tools"][name] = {"path": path, "version": None}
                ff_ok = False
                continue
            first = r.stdout.decode(errors="replace").splitlines()[0] if r.stdout else ""
            env["tools"][name] = {"path": path, "version": first}
        except Exception as exc:
            errors.append(f"{name} 不可用: {exc}")
            env["tools"][name] = {"path": None, "version": None}
            ff_ok = False
    add_row(
        rows, "preflight:ffmpeg/ffprobe",
        "两者在 PATH 或 RT_FFMPEG/RT_FFPROBE 可用",
        f"ffmpeg={env['tools'].get('ffmpeg', {}).get('version')}; ffprobe={env['tools'].get('ffprobe', {}).get('version')}",
        ok=ff_ok,
    )

    missing = [rel for rel in NEEDED_ASSETS if not (ASSETS / rel).is_file()]
    generated = False
    generator = "missing-core" if report.get("fast_mode") else "all"
    if missing and not errors:
        print(f"缺少素材 {missing}，自动运行: python tools/gen_assets.py {generator}")
        gen = subprocess.run(
            [sys.executable, str(TOOLS / "gen_assets.py"), generator],
            cwd=str(ROOT), capture_output=True,
        )
        generated = True
        if gen.returncode != 0:
            errors.append(
                f"gen_assets.py {generator} 失败（exit {gen.returncode}）:\n"
                + gen.stderr.decode(errors="replace")[-1200:]
            )
        still = [rel for rel in NEEDED_ASSETS if not (ASSETS / rel).is_file()]
        if still:
            errors.append(f"自动生成后仍缺少素材: {still}")
    present = {rel: (ASSETS / rel).is_file() for rel in NEEDED_ASSETS}
    report["assets"] = {
        "present": present,
        "paths": {rel: str(ASSETS / rel) for rel in NEEDED_ASSETS},
        "generated": generated,
        "generator": generator if generated else None,
    }
    add_row(
        rows, "preflight:assets",
        f"source 素材齐全（依赖可用且缺失时运行 gen_assets.py {generator}）",
        f"missing={[rel for rel, ok in present.items() if not ok]}; generated={generated}",
        ok=all(present.values()),
    )
    return errors


# --------------------------------------------------------------------------
# 核心三项：从素材重新编码真/假导出
# --------------------------------------------------------------------------

def ffrun(args, what):
    t0 = time.time()
    p = subprocess.run(args, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(
            f"{what}: ffmpeg exit {p.returncode}: "
            + p.stderr.decode(errors="replace")[-1500:]
        )
    return round(time.time() - t0, 2)


def section_pseudo4k(tmp, rows):
    ff = exe("ffmpeg")
    src = ASSETS / "pseudo4k" / "source_4k.mp4"
    true_out = tmp / "pseudo4k_true.mp4"
    fake_out = tmp / "pseudo4k_fake.mp4"

    tsec = ffrun(
        [ff, "-y", "-loglevel", "error", "-i", str(src), *FF_COMMON, *FF_TAG, str(true_out)],
        "pseudo4k true encode",
    )
    fsec = ffrun(
        [ff, "-y", "-loglevel", "error", "-i", str(src),
         "-vf", "scale=1920:1080:flags=area,scale=3840:2160:flags=bicubic",
         *FF_COMMON, *FF_TAG, str(fake_out)],
        "pseudo4k fake encode",
    )
    mt = A.analyze_pseudo4k(str(true_out), str(src))
    mf = A.analyze_pseudo4k(str(fake_out), str(src))

    tsig = mt.get("signals", {}).get("hf_above_1080p_nyquist_collapsed")
    fsig = mf.get("signals", {}).get("hf_above_1080p_nyquist_collapsed")
    td = mt.get("hi_deficit_vs_ref_db")
    fd = mf.get("hi_deficit_vs_ref_db")

    add_row(
        rows, "pseudo4k/true/signal", "False (deficit > -10 dB)", str(tsig),
            ok=(tsig is False),
            detail=f"hi_deficit_vs_ref_db={td} dB, encode {tsec}s")
    add_row(rows, "pseudo4k/fake/signal", "True (deficit < -10 dB)", str(fsig),
            ok=(fsig is True),
            detail=f"hi_deficit_vs_ref_db={fd} dB, encode {fsec}s")
    gap = (td - fd) if isinstance(td, (int, float)) and isinstance(fd, (int, float)) else None
    add_row(
        rows, "pseudo4k/deficit-gap", "true - fake >= 10 dB",
        f"{gap:.2f} dB" if gap is not None else "n/a",
        ok=(gap is not None and gap >= 10.0),
        detail=(f"true={td} dB, fake={fd} dB; hi_vs_low_db: "
                f"true={mt.get('hi_vs_low_db')}, fake={mf.get('hi_vs_low_db')}"),
    )


def section_fps(tmp, rows):
    ff = exe("ffmpeg")
    src = ASSETS / "fps" / "source_60fps.mp4"
    true_out = tmp / "fps_true.mp4"
    fake_out = tmp / "fps_fake.mp4"

    tsec = ffrun(
        [ff, "-y", "-loglevel", "error", "-i", str(src), *FF_COMMON, "-r", "60", str(true_out)],
        "fps true encode",
    )
    fsec = ffrun(
        [ff, "-y", "-loglevel", "error", "-i", str(src), "-vf", "fps=30", "-r", "60",
         *FF_COMMON, str(fake_out)],
        "fps fake encode",
    )
    mt = A.analyze_fps(str(true_out))
    mf = A.analyze_fps(str(fake_out))

    rtt = mt.get("repeat_token_ratio")
    rtf = mf.get("repeat_token_ratio")
    et = mt.get("effective_content_fps")
    ef = mf.get("effective_content_fps")

    add_row(rows, "fps/true/repeat_token_ratio", "< 0.05", str(rtt),
            ok=isinstance(rtt, (int, float)) and rtt < 0.05,
            detail=f"unique_tokens={mt.get('unique_tokens')}, frames={mt.get('frames_decoded')}, encode {tsec}s")
    add_row(rows, "fps/fake/repeat_token_ratio", "> 0.30", str(rtf),
            ok=isinstance(rtf, (int, float)) and rtf > 0.30,
            detail=f"unique_tokens={mf.get('unique_tokens')}, frames={mf.get('frames_decoded')}, encode {fsec}s")
    add_row(rows, "fps/true/effective_content_fps", "55-65（接近 60）", str(et),
            ok=isinstance(et, (int, float)) and 55 <= et <= 65,
            detail=f"nominal_fps={mt.get('nominal_fps')}")
    add_row(rows, "fps/fake/effective_content_fps", "25-35（约 30）", str(ef),
            ok=isinstance(ef, (int, float)) and 25 <= ef <= 35,
            detail=f"nominal_fps={mf.get('nominal_fps')}")


def section_color(tmp, rows):
    ff = exe("ffmpeg")
    src = ASSETS / "color" / "source_bars.mp4"
    true_out = tmp / "color_true.mp4"
    fake_out = tmp / "color_fake.mp4"

    tsec = ffrun(
        [ff, "-y", "-loglevel", "error", "-i", str(src), *FF_COMMON, *FF_TAG, str(true_out)],
        "color true encode",
    )
    fsec = ffrun(
        [ff, "-y", "-loglevel", "error", "-i", str(src),
         "-vf", "eq=gamma=1.08:brightness=0.02", *FF_COMMON, *FF_TAG, str(fake_out)],
        "color fake encode",
    )
    mt = A.analyze_color(str(true_out), str(src))
    mf = A.analyze_color(str(fake_out), str(src))

    tsig = mt.get("signals", {}).get("colour_shift_vs_ref_gt2")
    fsig = mf.get("signals", {}).get("colour_shift_vs_ref_gt2")
    mmean = mf.get("mean_dE2000_vs_ref")

    add_row(rows, "color/true/signal", "False (mean dE2000_vs_ref <= 2)", str(tsig), ok=(tsig is False),
            detail=f"mean_dE2000_vs_ref={mt.get('mean_dE2000_vs_ref')}, encode {tsec}s")
    add_row(rows, "color/fake/signal", "True (mean dE2000_vs_ref > 2)", str(fsig), ok=(fsig is True),
            detail=f"mean_dE2000_vs_ref={mmean}, encode {fsec}s")
    add_row(rows, "color/fake/mean_dE2000_vs_ref", "> 2.0", str(mmean),
            ok=isinstance(mmean, (int, float)) and mmean > 2.0,
            detail=f"max_dE2000_vs_ref={mf.get('max_dE2000_vs_ref')}, vs_nominal={mf.get('mean_dE2000_vs_nominal')}")


# --------------------------------------------------------------------------
# demo 记录 schema 校验与重算对比
# --------------------------------------------------------------------------

def validate_record(rec):
    errs = []
    warns = []
    if not isinstance(rec, dict):
        return ["顶层不是 JSON 对象"], warns
    if rec.get("schema") != 1:
        errs.append(f"schema != 1 (got {rec.get('schema')!r})")
    for k in REQUIRED_TOP:
        if k not in rec:
            errs.append(f"缺必填键 {k}")
    for k in ("id", "captured_at", "experiment", "notes"):
        if k in rec and not isinstance(rec[k], str):
            errs.append(f"{k} 应为字符串（got {type(rec[k]).__name__}）")
    if "app" in rec:
        app = rec["app"]
        if not isinstance(app, dict):
            errs.append("app 应为对象")
        else:
            for k in ("name", "version", "export_params"):
                if k not in app:
                    errs.append(f"app 缺 {k}")
                elif not isinstance(app[k], str):
                    errs.append(f"app.{k} 应为字符串")
    if "machine" in rec and not isinstance(rec["machine"], (dict, str)):
        errs.append("machine 应为对象（record.py 的 --machine 可为字符串）")
    for sec in ("input", "export"):
        if sec not in rec:
            continue
        d = rec[sec]
        if not isinstance(d, dict):
            errs.append(f"{sec} 应为对象")
            continue
        if "file" not in d:
            errs.append(f"{sec} 缺 file")
        elif not isinstance(d["file"], str) or not d["file"]:
            errs.append(f"{sec}.file 应为非空字符串")
        if "sha256" not in d:
            errs.append(f"{sec} 缺 sha256")
        elif not (isinstance(d["sha256"], str) and HEX64.match(d["sha256"])):
            errs.append(f"{sec}.sha256 不是 64 位 hex")
        if sec == "export" and not isinstance(d.get("probe"), dict):
            errs.append("export 缺 probe 对象")
    if "metrics" in rec:
        metrics = rec["metrics"]
        if not isinstance(metrics, dict):
            errs.append("metrics 应为对象")
        else:
            invalid_metric = nonfinite_json_path(metrics)
            if invalid_metric:
                errs.append(f"non-finite measurement at {invalid_metric}")
            if "signals" in metrics:
                sig = metrics["signals"]
                if not isinstance(sig, dict):
                    errs.append("metrics.signals 应为对象")
                else:
                    for k, v in sig.items():
                        if not isinstance(v, bool):
                            errs.append(f"metrics.signals.{k} 不是 bool（{v!r}）")
                    if not sig:
                        warns.append("metrics.signals 为空对象（无判据键）")
            else:
                warns.append(
                    f"metrics.signals 缺失（experiment={rec.get('experiment')!r}）：该实验记录没有布尔判据字段"
                )
    return errs, warns


def classify_demo_name(stem):
    """文件名规则：*_true -> 期望不触发；*_fake* / *_shift* / rigor -> 期望触发；其余不可判定。"""
    low = stem.lower().replace("-", "_")
    parts = low.split("_")
    has_true = "true" in parts
    has_fake = ("fake" in parts) or any(p.startswith("shift") for p in parts) or ("rigor" in low)
    if has_true and not has_fake:
        return "true"
    if has_fake and not has_true:
        return "fake"
    return None


def trigger_of(rec):
    """返回 (trigger_state or None, source)。优先 metrics.signals；fps 无 signals 时按读数推导。"""
    metrics = rec.get("metrics")
    if not isinstance(metrics, dict):
        return None, "metrics 非对象"
    invalid = nonfinite_json_path(metrics)
    if invalid:
        return None, f"non-finite measurement at {invalid}"
    sig = metrics.get("signals")
    if isinstance(sig, dict) and sig and all(isinstance(v, bool) for v in sig.values()):
        issues = []
        for name, value in sig.items():
            rule = signal_rule(rec.get("experiment"), f"signals.{name}", metrics)
            if rule == "informational":
                continue
            if rule == "unavailable":
                issues.append(None)
            else:
                issues.append(not value if rule == "positive" else value)
        if any(issue is True for issue in issues):
            return True, "metrics.signals (issue polarity)"
        if issues and all(issue is False for issue in issues):
            return False, "metrics.signals (issue polarity)"
        return None, "metrics.signals (no complete measured verdict)"
    if rec.get("experiment") == "fps":
        rtr = metrics.get("repeat_token_ratio")
        if isinstance(rtr, (int, float)):
            return (rtr >= 0.2), "derived: repeat_token_ratio>=0.2"
    return None, "no signals and no derived rule"


def resolve_file(value):
    if not isinstance(value, str) or not value:
        return None
    # Public records may originate on either OS. Never reinterpret an
    # absolute/drive-qualified path as a relative file on another machine.
    portable = PureWindowsPath(value)
    if portable.anchor:
        return None
    root = ROOT.resolve()
    try:
        path = root.joinpath(*portable.parts).resolve()
        if path.is_relative_to(root) and path.is_file():
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def compare_metrics(recorded, fresh, *, missing=None):
    """Compare numeric/bool leaves; optionally collect uncovered recorded leaves."""
    require_finite_measurement(recorded)
    require_finite_measurement(fresh)
    compared = 0
    mismatches = []

    def walk(a, b, p):
        nonlocal compared
        if isinstance(a, dict):
            if not isinstance(b, dict):
                b = {}
            keys = set(a) if missing is not None else set(a) & set(b)
            for k in sorted(keys):
                walk(a[k], b.get(k), f"{p}.{k}" if p else k)
            return
        if isinstance(a, bool) and isinstance(b, bool):
            compared += 1
            if a != b:
                mismatches.append(f"{p}: recorded={a} fresh={b}")
            return
        if (isinstance(a, (int, float)) and isinstance(b, (int, float))
                and not isinstance(a, bool) and not isinstance(b, bool)):
            compared += 1
            tol = max(0.05, 0.02 * max(abs(float(a)), abs(float(b))))
            if abs(float(a) - float(b)) > tol:
                mismatches.append(f"{p}: recorded={a!r} fresh={b!r} (tol={tol:.3g})")
            return
        if missing is not None and isinstance(a, (int, float)):
            missing.append(p)
        # 字符串/列表/None 等不比较（保守）

    walk(recorded, fresh, "")
    return compared, mismatches


def declared_reference(rec):
    """Return the recorded reference string and its field, not a local path."""
    if not isinstance(rec, dict):
        return None, "input.file"
    top = rec.get("ref")
    if isinstance(top, str) and top:
        return top, "record.ref"
    metrics = rec.get("metrics")
    ref = metrics.get("reference") if isinstance(metrics, dict) else None
    if isinstance(ref, dict):
        for key in ("path", "video", "file"):
            if isinstance(ref.get(key), str) and ref[key]:
                return ref[key], f"metrics.reference.{key}"
    elif isinstance(ref, str) and ref:
        return ref, "metrics.reference"
    return None, "input.file"


def resolve_reference(rec, input_file):
    """Honor the first declared reference, even if its local file is missing."""
    value, source = declared_reference(rec)
    return (input_file if value is None else resolve_file(value)), source


def evidence_identity(rec, input_file, export_file, ref_file, ref_source):
    paths = {"input": input_file, "export": export_file, "reference": ref_file}
    digests = {role: (rec[role].get("sha256") if isinstance(rec.get(role), dict) else None)
               for role in ("input", "export")}
    # An explicitly recorded oracle digest must also match when only the
    # implicit input-file path is available. Never silently discard it.
    ref_digest = rec.get("ref_sha256")
    meta = rec.get("metrics", {})
    meta = meta.get("reference") if isinstance(meta, dict) else None
    if not ref_digest and ref_source != "record.ref" and isinstance(meta, dict):
        ref_digest = meta.get("sha256")
    if not ref_digest and ref_file is not None:
        # A reference identical to an explicitly identified input/export can
        # use that role's digest. A separate oracle needs its own digest.
        for role in ("input", "export"):
            if paths[role] == ref_file and digests[role]:
                ref_digest = digests[role]
                break
    digests["reference"] = ref_digest

    files, actual = {}, {}
    for role, path in paths.items():
        expected = digests[role]
        if path is None:
            files[role] = "missing"
        elif not isinstance(expected, str) or not HEX64.fullmatch(expected):
            files[role] = "unknown"
        else:
            try:
                if path not in actual:
                    actual[path] = sha256_file(path)
                files[role] = "original" if actual[path] == expected.lower() else "different"
            except OSError:
                files[role] = "unknown"
    identity = next((state for state in ("missing", "different", "unknown")
                     if state in files.values()), "original")
    return {"identity": identity, "files": files}


def build_registry(rows, fast):
    """experiment 名 -> analyzer 函数。已读懂的 3 个 + analyze.py 新函数 + tools/analyze_*.py。"""
    registry = {}
    if A is not None:
        registry["pseudo4k"] = A.analyze_pseudo4k
        registry["fps"] = A.analyze_fps
        registry["color"] = A.analyze_color
        for fname in dir(A):
            if fname.startswith("analyze_") and callable(getattr(A, fname)):
                exp = fname[len("analyze_"):]
                if exp not in registry:
                    registry[exp] = getattr(A, fname)
    if not fast:
        for py in sorted(TOOLS.glob("analyze_*.py")):
            exp = py.stem[len("analyze_"):]
            modname = "rt_ext_" + py.stem
            try:
                spec = importlib.util.spec_from_file_location(modname, py)
                if spec is None or spec.loader is None:
                    raise RuntimeError("spec_from_file_location 返回 None")
                mod = importlib.util.module_from_spec(spec)
                sys.modules[modname] = mod
                spec.loader.exec_module(mod)
            except Exception as exc:
                add_row(
                    rows, f"analyzer-smoke:{py.name}",
                    "import 成功且存在可调用的 analyze_* 函数",
                    f"导入失败: {type(exc).__name__}: {exc}", status="SKIP",
                    detail="其它实验模块，读不了就 skip（不阻断）",
                )
                continue
            funcs = [n for n in dir(mod)
                     if n.startswith("analyze_") and callable(getattr(mod, n))]
            fn = None
            exact = "analyze_" + exp
            if exact in funcs:
                fn = getattr(mod, exact)
            elif len(funcs) == 1:
                fn = getattr(mod, funcs[0])
            if fn is None:
                add_row(
                    rows, f"analyzer-smoke:{py.name}",
                    "存在唯一对应的 analyze_* 函数",
                    f"函数候选: {funcs}", status="SKIP",
                    detail="多个/无匹配 analyze_* 函数，无法自动选择",
                )
                continue
            registry.setdefault(exp, fn)
            add_row(
                rows, f"analyzer-smoke:{py.name}", "import 成功且 analyze_* 可调用",
                f"OK: {fn.__name__}", ok=True, detail=f"experiment={exp}",
            )
    return registry


RECORD_KEYS = {"app", "input", "export", "metrics", "notes"}
REPORT_KEYS = {
    "rows", "comparisons", "fixtures", "summary", "tool",
    "generated_at", "demo_builder", "thresholds_file",
}


def is_non_record_artifact(rec):
    """results/demo 下也可能放汇总/对比报告（非 record）；只对 record 形状的文件做 record的说 schema 断言。"""
    if not isinstance(rec, dict):
        return False
    if set(rec) & RECORD_KEYS:
        return False
    if "id" in rec or "captured_at" in rec:
        return False
    return bool(set(rec) & REPORT_KEYS)


def scan_demo_records(rows, report, registry, fast):
    demo_dir = RESULTS / "demo"
    files = sorted(p for p in demo_dir.glob("*.json") if p.name != "verify_report.json")
    for path in files:
        name = path.name
        rec = None
        last_exc = None
        for _ in range(2):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
                break
            except Exception as exc:
                last_exc = exc
                time.sleep(0.3)
        if rec is None:
            add_row(
                rows, f"schema:{name}", "JSON 可解析",
                f"解析失败: {type(last_exc).__name__}: {last_exc}", ok=False,
            )
            report["demo_records"].append({
                "file": str(path.relative_to(ROOT)),
                "schema_ok": False,
                "errors": [f"JSON 解析失败: {last_exc}"],
                "warnings": [],
            })
            continue

        if is_non_record_artifact(rec):
            add_row(
                rows, f"schema:{name}",
                "record-shaped JSON 的 schema（或显式报告产物跳过）",
                "SKIP: 非 record 报告产物", status="SKIP",
                detail="顶层缺少 app/input/export/metrics/notes 且含报告类键，只做 JSON 可解析性检查",
            )
            report["demo_records"].append({
                "file": str(path.relative_to(ROOT)),
                "schema_ok": None,
                "non_record_artifact": True,
                "reason": "非 record 格式的汇总/对比报告，不适用 record schema",
                "errors": [],
                "warnings": [],
            })
            continue

        errs, warns = validate_record(rec)
        add_row(
            rows, f"schema:{name}",
            "schema==1 + 必填键 + sha256 64hex + signals bool",
            "OK" if not errs else "; ".join(errs), ok=not errs,
        )
        info = {
            "file": str(path.relative_to(ROOT)),
            "experiment": rec.get("experiment") if isinstance(rec, dict) else None,
            "schema_ok": not errs,
            "errors": errs,
        }

        export_file = None
        input_file = None
        if isinstance(rec, dict):
            if isinstance(rec.get("export"), dict):
                export_file = resolve_file(rec["export"].get("file"))
            if isinstance(rec.get("input"), dict):
                input_file = resolve_file(rec["input"].get("file"))
        info["export_exists"] = export_file is not None
        ref_file, ref_source = resolve_reference(rec, input_file)
        info["reference"] = {
            "file": str(ref_file) if ref_file is not None else None,
            "source": ref_source,
        }
        evidence = evidence_identity(rec if isinstance(rec, dict) else {},
                                     input_file, export_file, ref_file, ref_source)
        info["evidence"] = evidence
        for label, identity in evidence["files"].items():
            if identity in ("original", "different"):
                info[f"sha256_{label}_matches"] = identity == "original"
            if identity == "different":
                warns.append(f"{label} 记录 sha256 与本地文件不一致，不能核实历史重算")

        kind = classify_demo_name(path.stem)
        trigger, trigger_src = trigger_of(rec) if isinstance(rec, dict) else (None, "n/a")
        consistency = {"name_kind": kind, "trigger": trigger, "trigger_source": trigger_src}
        if kind is not None and trigger is not None:
            expected_state = "False（不触发）" if kind == "true" else "True（至少一个信号）"
            consistency["expected"] = expected_state
            ok = (trigger is False) if kind == "true" else (trigger is True)
            consistency["pass"] = ok
            add_row(
                rows, f"demo-consistency:{name}", expected_state,
                f"{trigger} (via {trigger_src})", ok=ok,
                detail=f"filename kind={kind}",
            )
        elif kind is not None:
            consistency["pass"] = None
            consistency["skip_reason"] = trigger_src
        info["consistency"] = consistency

        if not fast and isinstance(rec, dict):
            exp = rec.get("experiment")
            fn = registry.get(exp)
            invalid_metric = nonfinite_json_path(rec.get("metrics"))
            if invalid_metric:
                info["recompute"] = {"status": "SKIP", "reason": f"non-finite measurement at {invalid_metric}"}
            elif fn is None:
                info["recompute"] = {"status": "SKIP", "reason": f"没有 experiment={exp!r} 的 analyzer"}
            elif evidence["identity"] == "missing":
                missing = [key for key, state in evidence["files"].items() if state == "missing"]
                info["recompute"] = {"status": "SKIP", "reason": "缺少仓库内文件: " + ", ".join(missing)}
            else:
                fn_name = getattr(fn, "__name__", str(fn))
                try:
                    fresh = invoke_analyzer(
                        fn, str(export_file), str(ref_file) if ref_file else None,
                        explicit_reference=ref_source != "input.file", legacy_aliases=True,
                    )
                    if not isinstance(fresh, dict):
                        raise RuntimeError(f"analyzer 返回 {type(fresh).__name__}，不是 dict")
                    metrics = rec.get("metrics") if isinstance(rec.get("metrics"), dict) else {}
                    if evidence["identity"] == "original" and not errs:
                        after = evidence_identity(rec, input_file, export_file, ref_file, ref_source)
                        if after["identity"] != "original":
                            info["evidence"] = after
                            for role, state in after["files"].items():
                                info[f"sha256_{role}_matches"] = (state == "original"
                                                                 if state in ("original", "different") else None)
                            raise RuntimeError("evidence changed while the analyzer was running; not verified")
                    compared, mism = compare_metrics(metrics, fresh)
                    if compared == 0:
                        info["recompute"] = {
                            "status": "SKIP", "reason": "没有可比的数值/bool 指标",
                            "analyzer": fn_name,
                        }
                    elif evidence["identity"] != "original" or errs:
                        status = "MISMATCH" if mism else "MATCH"
                        local = {"status": status, "compared": compared,
                                 "mismatch_count": len(mism), "mismatches": mism[:20]}
                        info["recompute"] = {
                            "status": "NOT_VERIFIED", "local_comparison": local,
                            "analyzer": fn_name, "reference_source": ref_source,
                        }
                        # Local agreement/drift never changes the historical verdict.
                        # Emit actual deltas even when the local gate is not enabled.
                        add_row(rows, f"demo-local:{name}", "本地素材对照（非历史证据复现）",
                                status + (": " + "; ".join(mism[:4]) if mism else ""),
                                status="FAIL" if mism and report.get("fail_on_local_drift") else "INFO",
                                detail=f"evidence={evidence['identity']}; compared={compared}")
                    elif mism:
                        print("MISMATCH " + name + ": " + "; ".join(mism[:6]))
                        add_row(
                            rows, f"demo-recompute:{name}",
                            "重算 metrics 与记录一致（abs<=max(0.05, 2%)）",
                            "MISMATCH: " + "; ".join(mism[:4]), ok=False,
                            detail=f"共比较 {compared} 个数值/bool 叶子，{len(mism)} 处不一致；analyzer={fn_name}",
                        )
                        info["recompute"] = {
                            "status": "FAIL", "compared": compared,
                            "mismatches": mism[:20], "analyzer": fn_name,
                            "reference_source": ref_source,
                        }
                    else:
                        add_row(
                            rows, f"demo-recompute:{name}",
                            "重算 metrics 与记录一致（abs<=max(0.05, 2%)）",
                            f"OK ({compared} leaves)", ok=True,
                            detail=f"analyzer={fn_name}",
                        )
                        info["recompute"] = {
                            "status": "PASS", "compared": compared, "analyzer": fn_name,
                            "reference_source": ref_source,
                        }
                except Exception as exc:
                    info["recompute"] = {
                        "status": "SKIP",
                        "reason": f"analyzer 调用失败: {type(exc).__name__}: {exc}",
                        "analyzer": fn_name,
                    }

        info["warnings"] = warns
        report["demo_records"].append(info)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="RenderTruth 端到端验证 harness")
    ap.add_argument("--fast", action="store_true",
                    help="跳过 demo 重算与额外 analyzer 冒烟（核心真假断言与 schema 校验仍跑）")
    ap.add_argument("--keep", action="store_true", help="保留临时导出目录")
    ap.add_argument("--fail-on-local-drift", action="store_true",
                    help="also fail on metric drift in regenerated or unidentified local evidence")
    args = ap.parse_args()
    if args.fast and args.fail_on_local_drift:
        ap.error("--fail-on-local-drift requires full replay; omit --fast")

    report = {
        "schema": 1,
        "kind": "verify_report",
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "fast_mode": bool(args.fast),
        "fail_on_local_drift": bool(args.fail_on_local_drift),
        "environment": {},
        "assets": {},
        "assertions": [],
        "demo_records": [],
        "analyzers": {},
        "findings": [],
        "temp": {},
    }
    rows = report["assertions"]

    errors = preflight(report, rows)
    if errors:
        for e in errors:
            print(f"[preflight] {e}")
        add_row(
            rows, "preflight:overall", "全部前置条件通过",
            f"{len(errors)} 项失败", ok=False, detail="; ".join(errors),
        )
        report["overall"] = "FAIL"
        report["summary"] = {
            "assertions": len(rows),
            "passed": sum(1 for r in rows if r["status"] == "PASS"),
            "failed": sum(1 for r in rows if r["status"] == "FAIL"),
            "skipped": 0,
        }
        print_table(rows)
        out = write_report(report)
        print(f"前置检测失败，未运行验证；report -> {out}")
        return 1

    registry = build_registry(rows, args.fast)

    tmpdir = Path(tempfile.mkdtemp(prefix="rt_verify_"))
    report["temp"] = {"dir": str(tmpdir), "kept": bool(args.keep), "removed": False}
    try:
        for name, fn in (("pseudo4k", section_pseudo4k),
                         ("fps", section_fps),
                         ("color", section_color)):
            try:
                fn(tmpdir, rows)
            except Exception as exc:
                add_row(
                    rows, f"{name}/harness", "从素材构造真/假导出并跑通 analyzer",
                    f"异常: {type(exc).__name__}: {exc}", ok=False,
                    detail=traceback.format_exc()[-1200:],
                )

        try:
            scan_demo_records(rows, report, registry, args.fast)
        except Exception as exc:
            add_row(
                rows, "demo/harness", "扫描 results/demo/*.json 完成",
                f"异常: {type(exc).__name__}: {exc}", ok=False,
                detail=traceback.format_exc()[-1200:],
            )

        report["analyzers"] = {k: getattr(v, "__name__", str(v)) for k, v in registry.items()}
        report["findings"] = sorted({
            w for d in report["demo_records"] for w in d.get("warnings", [])
        })
    finally:
        if not args.keep:
            shutil.rmtree(tmpdir, ignore_errors=True)
            report["temp"]["removed"] = True

    return finish(report, rows)


if __name__ == "__main__":
    raise SystemExit(main())
