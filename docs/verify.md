# 验证 harness 使用说明

`tools/verify_all.py` 是 RenderTruth 的**自检入口**：不依赖用户、不依赖编辑器，一键验证
「分析器 + 测试素材 + 真假导出判据 + `results/demo` 记录 schema」整条链路。
它不评测任何编辑器；编辑器导出食谱见 [adapters/automation-recipes.md](../adapters/automation-recipes.md)。

## 怎么跑（PowerShell，仓库根目录）

```powershell
cd <仓库根目录>

python tools/verify_all.py          # 全量（默认）
python tools/verify_all.py --fast   # 只跑核心断言 + schema 校验
python tools/verify_all.py --keep   # 保留临时导出目录
```

| 选项 | 效果 |
|---|---|
| 默认 | 前置检测 → 三项真/假断言 → demo 记录 schema/一致性/重算 → 额外 analyzer 冒烟 |
| `--fast` | **跳过** demo metrics 重算与 `tools/analyze_*.py` 额外 analyzer 冒烟；前置检测、三项核心断言、schema 与命名一致性仍执行 |
| `--fail-on-local-drift` | 全量模式额外阻断本机重建/无摘要素材的数值漂移；不可与 `--fast` 同用。 |
| `--keep` | 不删 `tempfile` 临时目录，路径写到本次报告的 `temp.dir` |

- **退出码**：0 = 没有阻断性 FAIL（不是历史证据全部已验证）；1 = 有阻断性断言 FAIL，或前置检测失败；2 = CLI 参数错误。`SKIP` 不是失败。
- **落档**：每次运行新建 `verification-reports/verify-<UTC时间>-<唯一后缀>.json`（`schema=1`、`kind=verify_report`），
  含 `environment / assets / assertions[] / demo_records[] / analyzers / findings / temp / summary / overall` 等键。成功与预检失败均在终端最后打印本次路径；该目录不纳入 Git，也不进入报告站输入。读取旧固定路径的脚本应改用本次打印的路径。
- **stdout**：每条断言一行表格 `case | expected | got | PASS/FAIL`；有重算不一致时额外打印
  `MISMATCH <文件名>: …`。`SKIP` 的断言同样出现在表格与本次验证报告里。

## 复核单条记录

`tools/replay.py` 复核的是一条既有测量，而不是全仓库自检。显式传入要读的本地文件；JSON 的旧路径只用于判断参考基线和别名，不用于打开文件。搬过目录、换了系统或文件名也可以，只要实际字节一致。

```console
python tools/replay.py run.json --input "inputs/source.mp4" --export "exports/result.mp4"
python tools/replay.py audio.json --input "inputs/source.wav" --export "exports/result.wav" --ref "refs/baseline.wav"
```

- 原记录没有独立参考时，以输入素材为基线，不加 `--ref`。若另指定了参考，必须匹配参考摘要；独立参考缺少摘要不会用输入文件替代。顶层 `ref` 可省略、为 null 或提供非空路径；格式错误的路径描述、无路径却提供参考摘要，以及没有顶层路径时的参考列表都算无效记录。旧版 `metrics.reference` 单个数值或布尔值按普通指标比较；无路径的统计对象不另指一份参考文件。摘要只核对所给字节是否吻合，不能证明记录的来源、编辑器版本或环境。
- 回放分析前后核对文件字节；按仓库已有容差 `max(0.05, 2%)` 比较原记录的对象内数值叶子，布尔值必须真假一致。若没比到任何读数，或新分析器缺少原有字段（含把布尔改成数字），不算通过。列表（例如重复帧位置）、文字、null 不参与比较；额外新增字段不阻断。
- stdout 是 UTF-8 JSON，无报告文件、不会生成或改写素材。媒体依赖只用于本条记录的分析器，不会跑其他实验。复核旧版记录时，出现不一致可以用同一版分析器再试，不代表编辑器退步。

| 退出码 | JSON `status` | 意义 |
|---|---|---|
| 0 | `match` | 原始文件匹配、记录的可比读数均覆盖且相符 |
| 1 | `mismatch` | 原始文件匹配、至少一个可比读数确认不同（也列出可能缺测） |
| 2 | `error` | 参数、JSON 或记录无效（参数解析错误只出现在 stderr） |
| 3 | `unverified` | 缺文件、摘要不符/不可验证、不能重算或覆盖不足 |

## GitHub CI 的媒体校验

GitHub 托管的 Ubuntu 24.04 和 Windows Server 2025 各确认 NumPy、音频测试的 SciPy、FFmpeg、ffprobe 与 libx264 可用，然后各运行一次相同的完整测试。CI 要求零跳过，实际生成并解码原生 60fps / 30→60fps 合成对照；还检查含中文、空格的媒体路径、默认记录文件名和重定向后的 UTF-8 输出。Windows 使用固定版本且下载后校验摘要的 Gyan 构建（[FFmpeg 官网所列的第三方 Windows 构建](https://ffmpeg.org/download.html#build-windows)）。已安装媒体依赖的本机可在仓库根目录运行 `python .github/scripts/run_media_checks.py` 复跑同一门槛；普通 `unittest discover` 仍可在没有媒体依赖时跳过对应测试。该 CI 不等同于下文需要全部素材的 `verify_all.py`。

## 前置检测（失败即 exit 1，不再往下跑）

1. **Python 依赖**：`numpy` 必须可导入（缺 → 报错）；`cv2 / PIL / scipy` 的缺失不会让整个预检失败；音频 Welch 频谱重算单独需要 SciPy（`python -m pip install scipy`）。仅复跑 FPS 无须安装 SciPy。
   `tools/analyze.py` 导入失败也算前置失败，并给出真实异常。
2. **ffmpeg / ffprobe**：通过 `rtcommon.exe()` 解析（PATH 或 `RT_FFMPEG` / `RT_FFPROBE`），
   各自 `-version` 必须可运行。
3. **素材**：检查
   - `assets/pseudo4k/source_4k.mp4`
   - `assets/fps/source_60fps.mp4`
   - `assets/color/source_bars.mp4`
   - `assets/color/bars_nominal.json`

   只有必需依赖全部通过，才会自动生成缺失素材。`--fast` 调用 `python tools/gen_assets.py missing-core`，
   只补这四项里缺少的文件，不重编码已有源，不生成音频/HDR/字幕或演示导出。
   素材生成完成后才原子写入目标路径；若挂载的文件系统不支持该操作，请使用支持原子新建的本地磁盘，程序不会留下半成品。
   默认全量验证保持 `python tools/gen_assets.py all`：若任一核心素材缺失，会重建完整合成素材和演示夹具；
   要保留已有媒体时，建议先备份，或先手动运行 `missing-core` 后按需生成其他实验的素材。

## 三项核心断言（全部在临时目录从素材重新编码）

真/假导出共享 `libx264 -preset fast -crf 12 -pix_fmt yuv420p`（伪 4K 另加 bt709 的
colorspace/primaries/trc/range 标签），fake 只变一个变量。

| case | 真导出 | 假导出 | 断言 |
|---|---|---|---|
| `pseudo4k/true/signal` | `source_4k` 重编码 crf12 | — | `signals.hf_above_1080p_nyquist_collapsed is False` |
| `pseudo4k/fake/signal` | — | `-vf scale=1920:1080:flags=area,scale=3840:2160:flags=bicubic` 后同参数编码 | 该 signal `is True` |
| `pseudo4k/deficit-gap` | — | — | 真 `hi_deficit_vs_ref_db` − 假 `hi_deficit_vs_ref_db` `>= 10 dB` |
| `fps/true/repeat_token_ratio` | `source_60fps` 重编码 + `-r 60` | — | `< 0.05` |
| `fps/fake/repeat_token_ratio` | — | `-vf fps=30` 再 `-r 60` | `> 0.30` |
| `fps/true/effective_content_fps` | — | — | `55–65`（接近 60） |
| `fps/fake/effective_content_fps` | — | — | `25–35`（约 30） |
| `color/true/signal` | `source_bars` 重编码 | — | `signals.colour_shift_vs_ref_gt2 is False` |
| `color/fake/signal` | — | `-vf eq=gamma=1.08:brightness=0.02` 后同参数编码 | 该 signal `is True` |
| `color/fake/mean_dE2000_vs_ref` | — | — | `> 2.0` |

pseudo4k/color 的 analyzer 以 `source_*.mp4` 作为 ref；阈值与
[specs/01-pseudo-4k.md](../specs/01-pseudo-4k.md)、[specs/02-fps.md](../specs/02-fps.md)、
[specs/03-color.md](../specs/03-color.md) 保持一致。实际读数写在断言的 `detail` 字段
（例如 pseudo4k 的 `hi_deficit_vs_ref_db`、color 的 `mean_dE2000_vs_ref`）。

## `results/demo/*.json` 检查

目录下除 `verify_report.json` 外的所有 `.json` 都会扫描。JSON 解析最多重试 2 次，避免并发写入瞬时半成品。

### 1. schema 校验（record 形状的文件）

- 顶层必须是对象，`schema == 1`；
- 必填键：`schema / id / captured_at / experiment / app / machine / input / export / metrics / notes`；
- `id / captured_at / experiment / notes` 为字符串；`app` 为对象且 `name / version / export_params` 为字符串；
  `machine` 为对象或字符串；
- `input` 与 `export` 均为对象，`file` 为非空字符串，`sha256` 为 64 位十六进制；`export` 还必须有 `probe` 对象；
- `metrics` 为对象；`metrics.signals` 若存在必须是对象且每个值都是真正的 `bool`
  （`0/1`、字符串都会 FAIL）；`signals` 缺失只记 warning，不算 FAIL。

**非 record 的汇总/对比报告**：如果顶层没有 `app/input/export/metrics/notes` 中任何一个，也没有
`id` 或 `captured_at`，但含 `rows / comparisons / fixtures / summary / tool / generated_at / demo_builder /
thresholds_file` 之一，则视为报告产物，**schema 断言记 SKIP**（例如 `hwenc_compare.json`、`regression_demo.json`）。
JSON 解析失败仍 FAIL。

### 2. 文件名与 signals 的一致性（只做可判定命名）

文件名 stem 小写、`-` 换成 `_` 后按 `_` 分词：

- 只含 `true`（没有 `fake` / `shift*` / `rigor` 命中）→ 期望**不触发**（没有 issue 信号）；
- 含 `fake` / `shift*` / `rigor`（没有单独的 `true` 词）→ 期望**至少一个 issue 信号**；
- 两者都有或都没有 → 不断言，只做 schema。

`trigger` 优先取 `metrics.signals`，并按所属实验解释。字幕的 `all_clear`、
硬编的 `actual_bitrate_within_10pct` / `vmaf_ge_90` / `psnr_avg_ge_35db` 为 true 表示该判据通过；
字幕的 `reference_used` 只是说明。硬编没有有效 VMAF 均值时，该布尔值不视为测量。
其它（包括扩展实验的同名字段）仍按 true 表示异常。一个已有的异常即可报告触发；
没有异常但有缺测，或只有说明字段，则未判定。
若没有 `signals` 且为历史 FPS，改按 `repeat_token_ratio >= 0.2` 推导。

### 3. 重算 metrics 并与记录对比（默认模式；`--fast` 跳过）

- 只解析仓库内的相对文件引用，兼容 `assets/fps/…` 和历史 Windows 记录的反斜杠。绝对路径、盘符/网络路径或指向仓库外的路径不会被当成本机素材。需有已注册 analyzer，以及可用的输入、导出和被选择的参考。
- 调用 analyzer 时兼容 `analyze_xxx(path, ref=None)` 及位置/关键字参数，名字含
  `ref/source/oracle/input/original` 的参数填解析后的 reference；递归比较记录 `metrics` 与重算结果的
  **数值/bool 叶子**，差值 ≤ `max(0.05, 0.02 × 两个值绝对值的较大者)` 算一致；
- **reference 解析优先级**（`resolve_reference`）：记录顶层 `ref` 字段 → `metrics.reference`
  （dict 取 `path` / `video` / `file`；或字符串）→ `input.file`。按第一个明确声明的路径取参考：若它缺失则不比较，绝不偷偷换用另一份输入；
  解析结果与来源写入本次验证报告的 `demo_records[].reference` 与 `recompute.reference_source`。
  素材 ≠ 参考基线的实验（如 subs 的 `--ref assets/subs/clean.mp4`）必须在记录顶层写 `ref`；
  `record.py --ref ...` 现在会把该参数写入顶层 `ref` 与 `ref_sha256`，缺失时可记录后补这个字段（或让 `metrics.reference` 含 `path`/`video`），
  否则重算只能退回 `input.file`，可能产生 MISMATCH。
- 每条记录的 `evidence.files` 分别标注 input/export/reference 的 `original`（SHA 相符）、`different`、`unknown`（无有效摘要或读不到）、`missing`。独立参考没有摘要时不推定已核实；若它就是具有已记录摘要的输入/导出文件，可以使用对应文件的摘要。
- 只有 schema 有效、三份证据身份均可核实，且可比字段符合原容差，才记为历史 `recompute.status=PASS`。同一批原字节发生数值漂移则 FAIL。这里核对的是可比指标，不认证软件来源或字体、驱动等外部环境。
- 对本机重新生成或未核实的字节仍按**相同容差**作本地比较：历史结果为 `NOT_VERIFIED`，另列 `local_comparison.status=MATCH/MISMATCH`、差异总数及最多 20 项样例。本地 MATCH 不计为历史通过；默认明确列出 MISMATCH 的 INFO 行与差值，不把不同文件的漂移当作历史失败。需要沿用以前“所有可比漂移均阻断”的保守门槛时，加 `--fail-on-local-drift`，本地 MISMATCH 即令命令退出 1。缺文件、无 analyzer 或无法计算时记 SKIP 原因，不凭空得出比较结果。非有限读数（NaN、±Infinity）不计为吻合：原记录异常会报告校验错误，重算产生异常会显示无法比较；不会因此重写旧文件。
- 终端与报告的 `replay_coverage` 按实际记录数单列历史通过/差异、本地相符/差异及未经比较数；`--fast` 刻意不重算。总断言 PASS 不代表整库历史结果已复现。

### 4. 其它实验 analyzer 冒烟（默认模式）

自动发现 `tools/analyze_<exp>.py`（文件名契约见 `tools/plugins.py`）：

- import 失败 → `analyzer-smoke:` 行记 **SKIP**；
- 存在 `analyze_<exp>` 或唯一一个 `analyze_*` 可调用函数 → 注册进 runtime registry 并 PASS；
- 否则 SKIP。注册后的 analyzer 会参与上述 demo 记录重算（带容差）。

## 新增实验怎么接入

基础接入**不需要改 `verify_all.py`**：

1. `tools/analyze_<exp>.py` 提供 `analyze_<exp>(path, ref=None) -> dict`（可加 `if __name__ == "__main__"` CLI），
   并返回含数值/bool 的 metrics；文件名遵守 `tools/plugins.py` 的约定。
2. `python tools/record.py --experiment <exp> …` 会自动接受该 experiment（record.py 动态发现 analyzer）。
3. 在 `results/demo/` 放记录并按 `*_true.json` / `*_fake*.json` / `*_shift*.json` 命名，
   验证时自动获得 schema、一致性、重算（export 仍存在且 analyzer 能跑时）。
   若 analyzer 使用的参考基线不是 input.file，请在记录顶层写
   `"ref": "相对仓库根的参考文件路径"`（或让 `metrics.reference` 含 `path`/`video`）；verify_all 会优先读取它。
4. 如果 demo 记录是汇总报告而不是 record，请保证顶层键符合上面的“非 record 报告”规则；否则更新
   `verify_all.py` 的 `REPORT_KEYS`。

**真/假硬断言需要新实验在 `verify_all.py` 里加一段。** 步骤：

1. 若需要新素材，把源文件加入 `NEEDED_ASSETS`，并确保 `gen_assets.py all` 能生成；
2. 新写 `def section_<exp>(tmp, rows):`：在 `tmp` 里编码真导出与只变一个变量的假导出，调用对应 analyzer，
   用 `add_row(rows, case, expected, got, ok=(...), detail=...)` 写断言；
3. 在 `main()` 的 `for name, fn in (...)` 列表里登记 `("<exp>", section_<exp>)`；
4. 若 analyzer 不在 `analyze.py`，按模块名 import（见下）——阈值只在 spec 与 harness 各有一份，保持一致。

```python
def section_new(tmp, rows):
    import analyze_new  # tools/analyze_new.py
    ff = exe("ffmpeg")
    src = ASSETS / "new" / "source.mp4"
    true_out, fake_out = tmp / "new_true.mp4", tmp / "new_fake.mp4"
    ffrun([ff, "-y", "-loglevel", "error", "-i", str(src), *FF_COMMON, str(true_out)], "new true")
    ffrun([ff, "-y", "-loglevel", "error", "-i", str(src),
           "-vf", "<here: 只变一个变量的假导出滤镜链>", *FF_COMMON, str(fake_out)], "new fake")
    mt = analyze_new.analyze_new(str(true_out), str(src))
    mf = analyze_new.analyze_new(str(fake_out), str(src))
    add_row(rows, "new/true/signal", "False", str(mt["signals"]["x"]),
            ok=(mt["signals"]["x"] is False))
    add_row(rows, "new/fake/signal", "True", str(mf["signals"]["x"]),
            ok=(mf["signals"]["x"] is True))
```

### `--fast` 模式（已实现）

推荐日常开发用 `python tools/verify_all.py --fast`：前置检测 + 三项核心断言 + demo 的 schema/命名一致性仍运行，
只跳过耗时的 demo 重算和外部 analyzer 导入。发布前或 CI 跑不带参数的全量。以后新增实验代价很高时，可把其
硬断言放进单独开关，但**不要把三项核心断言放进 `--fast` 的跳过范围**。

## 已知限制与维护提示

- 阈值是 spec 的镜像；改 spec 阈值时同步改 `verify_all.py` 的断言并重跑。
- 全量重算需要记录的 `export` 相对仓库根目录路径仍存在；迁移目录/清理 `assets` 后，
  相关记录重算会 SKIP（`demo_records[].recompute.status == "SKIP"`），schema 与命名一致性仍会检查。
- 对 `results/demo` 中的旧记录做 sha 校验时，若文件被替换会只出 warning；这是历史快照语义的有意取舍。
- 若多 agent 并发编辑 `tools/analyze_*.py`，可能看到短暂的 analyzer-smoke SKIP；这不等于仓库 FAIL，空闲时重跑确认。
- 全量默认模式可能因外部 analyzer（如 `analyze_hdr.py`、`analyze_subs.py` 等）缺函数而 SKIP；这是
  “宁可保守”的设计：只对读懂的 pseudo4k / fps / color 做真/假硬断言，对其它实验只做可做的 smoke 与重算。

## 当前参考读数（2026-12-16 本机全量跑通）

| 项 | 读数 | 断言 |
|---|---|---|
| pseudo4k 真 / 假 signal | False / True | PASS |
| pseudo4k hi_deficit 差 | 真与假的 `hi_deficit_vs_ref_db` 差 ≥ 10 dB | PASS |
| fps 真 / 假 repeat_token_ratio | 约 0.0084 / 约 0.5126 | PASS |
| fps 真 / 假 effective_content_fps | 约 59.5 / 约 29.5 | PASS |
| color 真 / 假 signal | False / True | PASS |
| color 假 mean_dE2000_vs_ref | 约 3.4 | PASS |
| results/demo 记录 | schema/一致性/重算均 PASS；新增 `subs_fake_nosubs` / `subs_fake_partial` 的 `missing_cue` 负例重算通过 | PASS |

**2026-12-16 全量实测**（Python 3.14.3 / ffmpeg 8.1.1 / RTX 3060）：
`77 PASS, 0 FAIL, 1 SKIP -> PASS`（SKIP = `regression_demo.json` 属非 record 报告产物），退出码 0；
历史快照见 [results/demo/verify_report.json](../results/demo/verify_report.json)。以实际运行输出为准，上表只是本机一次快照。
