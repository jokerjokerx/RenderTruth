# 09 版本回归（升级前后画质漂移对比）

> 工具：`tools/regress.py`　夹具：`docs/regression-demo/`　汇总样例：`results/demo/regression_demo.json`

## 问题

同一实验（pseudo4k / fps / color）、同一 app 的 old / new 两份 record（对应软件不同版本），要回答三件事：

1. 哪些可比的 scalar 指标发生漂移，`old -> new` 是否越过阈值；
2. `metrics.signals` 是否有信号从 `False` 变成 `True`（或反向）；
3. 检出回归时如何给 CI 一个可消费的退出码和 JSON 报告。

工具只比较 record JSON 里的指标，不重跑渲染。缺配对、字段只在单侧、probe 噪声都不判回归。

## 夹具

夹具全部为合成记录，由 `docs/regression-demo/build_demo.py` 生成并自检：

```powershell
python docs/regression-demo/build_demo.py
```

| 夹具 | old | new | 构造 | 预期 |
|---|---|---|---|---|
| `fixture1_signal_flip_and_metric` | DemoEditor 1.0 | 2.0 | `mean_dE2000_vs_ref` 0.30 -> 3.40；`colour_shift_vs_ref_gt2` false -> true | regressions=2，exit **1** |
| `fixture2_small_drift` | 1.0 | 1.1 | 各数值仅在阈值内微漂；`custom_metric` 未显式配置 | regressions=0，exit **0** |
| `fixture3_unpaired` | 1.0 | 2.0 | export 文件名由 `demoeditor_export.mp4` 改为 `demoeditor_export_v2.mp4` | pairs=0，unpaired=2，exit **0**，不误报 |

## 步骤

1. 采集：沿用 `tools/record.py` 对同一输入、同一导出模板分别记录旧版与新版，得到两个 record JSON（`schema=1`）。
2. 运行对比（单文件或目录均可）：

```powershell
python tools/regress.py --old docs/regression-demo/fixtures/fixture1_signal_flip_and_metric/old/record.json --new docs/regression-demo/fixtures/fixture1_signal_flip_and_metric/new/record.json --thresholds docs/regression-demo/thresholds.json --out report.json
```

3. 读取结果：stdout 打印人类可读表；`--out` 写完整 JSON 报告；`--json-only` 时 stdout 只输出纯 JSON（便于管道给 CI）。
4. 配对：
   - 主键 = `(experiment, app.name, input sha256，或 input.file 的 basename, export.file 的 basename)`；basename 先归一化 `/`、trim、小写。有 `input.sha256` 时优先用它。
   - 同侧同键多条记录保留 `captured_at`/`id` 最新者，其余列入 `duplicates`。
   - 先按主键 exact 配对；未配上的再试 fallback（experiment, app.name, input basename, export basename），两侧各恰好一条且至少一侧缺失输入哈希时才配，`match="fallback_names"` 并写 warning。
   - 其余单侧记录列 `unpaired`（`side` + experiment/app/version/input/export/file），不参与回归判定。
5. 比较：递归遍历两侧 metrics 的 numeric 叶子（path 如 `mean_dE2000_vs_ref`、`patches[0].dE2000_vs_ref`），跳过 bool 与非有限值；`probe` 子树、`signals`、配置 `ignore` 及默认噪声叶子不参与门控；配置 `info` 的字段只列 info。signals 另行遍历 bool 叶子。

## 指标与阈值

对每个配对指标计算：

- `delta = new - old`，`abs_delta = |delta|`，`rel = |delta| / |old|`；`old == 0` 且 `abs_delta > 0` 时 `rel = null` 并标 `rel_undefined`（报告里显示 `-`）。
- 阈值 JSON 形如：

```json
{
  "default": {"abs": 0.1, "rel": 0.05},
  "metrics": {
    "mean_dE2000_vs_ref": {"abs": 2.0},
    "hi_retention_vs_ref_db": {"abs": 0.5},
    "effective_content_fps": {"abs": 0.5, "rel": 0.02}
  },
  "info": ["custom_score"]
}
```

- `metrics` 的 key 可以是完整 path、叶子名或 fnmatch 模式；值可以是数字（等价 `{abs: 数字}`）或 `{abs?, rel?}`。
- 阈值解析顺序：
  1. `thresholds.metrics` 命中（完整 path、叶子名、fnmatch，任一首次命中）；
  2. 名字类别：叶子含 `psnr` 或匹配 `(^|_)db(_|$)` → `abs=0.5`（PSNR dB 类）；叶子含 `de2000` 或匹配 `(^|_)(de|deltae|delta_e)(_|$)` → `abs=2.0`（ΔE 类）；
  3. 无更具体配置时落回 `thresholds.default`（内置默认 `abs=0.1` 且 `rel=0.05`），并在该行阈值上标记 `unthresholded: true`，人读表显示 `abs>0.1&rel>5% [unthresholded]`。
- `ignore`/`info` 也是阈值文件的可选数组：`ignore` 里匹配的路径直接不参与比较；`info` 里匹配的路径只列 info、不门控。
- 越阈规则：`abs` 与 `rel` 同时给出时必须两者都超（AND）；只给一个则只看该维度；严格大于 `>`。
- `unthresholded: true` 的含义：该指标没有专门标定阈值，目前用通用默认，仍会判定；建议为你的 pipeline 在阈值文件里为关键指标配置更紧的阈值。
- 数值指标按绝对值判定，两个方向都算回归：画质明显变好与明显变差都会触发；需要方向性时按指标调整阈值或人工复核。
- 颜色分析的 signal 阈值（mean ΔE2000 vs ref > 2.0）由 `analyze.py` 负责，回归工具只比较 signal 布尔值。

## 判定

单个配对内：

- numeric：`status="regression"` 当越阈，否则 `"ok"`；`suspected` 与之一致。
- signal：默认是异常标记，`False -> True` 判 `regression`，反向判 `improved`。实验 hwenc 的 `actual_bitrate_within_10pct`、`vmaf_ge_90`、`psnr_avg_ge_35db` 和 subs 的 `all_clear` 为达标标记，方向相反。subs 的 `reference_used` 仅表示是否使用参考，不触发回归。
- 两侧相同为 `ok`；仅一侧有测量为 `info_only_old/new`，两侧均不存在则不比较。无有效 VMAF 均值时不比较其达标标记，兼容旧版 hwenc 将未测写成 false 的记录。原始标志值不反转。
- pair 的 `status`：任一 regression 即 `"regression"`，否则 `"ok"`。

全局：

- `summary` 字段：`old_valid_records`、`new_valid_records`、`paired`、`unpaired`、`pairs_with_regression`、`regressions`、`signal_regressions`、`numeric_regressions`、`verdict`（`"regression"` / `"ok"` / `"insufficient_pairs"`）。
- JSON 报告顶层：`schema`、`tool`、`generated_at`、`old`、`new`、`thresholds`、`summary`、`pairs[]`、`unpaired[]`、`regressions[]`（扁平的回归条目，含 experiment/app/old_version/new_version）、`duplicates[]`、`info.skipped_files`。
- 只有 regression 才让退出码变 1；默认不因配对数量阻断 CI。
- 可选 `--min-pairs N`（非负整数，默认 0）：按实际配对的组数计数，不是文件数，也不代表每组的每项指标都有测量。N > 0 时报告新增 `summary.min_pairs`。若 `summary.paired < N` 且没有发现回归，返回 3、`verdict="insufficient_pairs"`，仍会打印完整报告和写入 `--out`。若已发现回归，则优先返回 1，不被样本不足掩盖。

## 陷阱

- **export 文件名进入配对主键**。改名会变成 unpaired（夹具 3），不会报回归；保持导出命名稳定，否则先对齐文件名再比。
- **输入 sha 与旧版不一致**：若两侧均有 SHA-256 且其值不同，即便文件同名也分别列入 `unpaired`，不比较指标、不触发回归。哈希只差字母大小写时仍视为相同。
- **缺配对不误报**：large drift + signal flip 只要没有 pair，也只是 unpaired（夹具 3）；这是刻意的保守策略。
- **probe 子树被忽略**：`metrics.probe.width` 等不参与比较；`--thresholds` 的 `ignore`/`info` 可进一步排除噪声字段。
- **同键重复记录**：同侧同一主键多次出现只保留 `captured_at`/`id` 最新者，其余列 duplicates；不要让旧记录悄悄覆盖新记录。
- **unthresholded 不是“不判”**：通用默认 `abs=0.1` AND `rel=0.05` 仍会触发；关键指标应显式配置阈值。
- **名字类别是启发式**：叶子含 `_db` 一律按 0.5、含 `de2000` 一律按 2.0；单位不同的同名指标会被误用阈值，必须用 thresholds 覆盖。
- **双向检测**：numeric 只看 `|new-old|`，画质明显变好也会回归；CI 里需要人工判断时，优先看 regressions 里的 delta 符号。
- **old == 0**：相对变化无定义，报告为 `-` 且 `rel_undefined: true`；看 abs 或单独配置阈值。
- **input 目录会递归读取所有 `*.json`**：非 record JSON、坏 JSON 会被跳过并列在 `info.skipped_files`；当 old/new 是目录时，工具不允许把新的 JSON 报告写在其中（包括子目录），以免下次扫描读到自己的报告。
- **数据是合成的**：demo 夹具用于 DemoEditor，不是真实渲染结果；它们证明判定逻辑与退出码，不代表任何实际版本的画质结论。

## 与 CI 集成（退出码语义）

| 退出码 | 含义 | CI 处理 |
|---|---|---|
| 0 | 无回归（`verdict=ok`；仍可能有 unpaired / skipped） | 通过 |
| 1 | 至少发现一条回归（signal 从好变坏或 numeric 越阈） | 失败 / 阻断合并，展示 JSON 与表格 |
| 2 | 输入或配置错误（路径不存在、无可用 schema=1 记录、阈值文件非法） | 失败，但标记为基础设施错误而非画质回归 |
| 3 | 未发现回归，但实际配对少于 `--min-pairs N` | 证据不足；先核对未配对记录的输入素材哈希和导出文件名 |

`--out FILE` 在完整 JSON 写入临时文件后才替换报告。目的地不能与任一输入或阈值文件相同；若 old/new 是两个明确的文件，同目录另取文件名保存报告仍可用。指定的报告无法写入时返回 2，错误写到 stderr。`--json-only` 只把 JSON 打到 stdout（便于管道）。默认 stdout 是可读表格。

GitHub Actions 示例：

```yaml
- name: Version regression (old -> new)
  shell: pwsh
  run: |
    python tools/regress.py `
      --old results/old `
      --new results/new `
      --min-pairs 1 `
      --thresholds docs/regression-demo/thresholds.json `
      --out regression.json
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

PowerShell 本地区分回归与错误：

```powershell
python tools/regress.py --old results/old --new results/new --min-pairs 1 --thresholds docs/regression-demo/thresholds.json --out regression.json
$code = $LASTEXITCODE
if ($code -eq 1) { Write-Output "REGRESSION"; exit 1 }
if ($code -eq 3) { Write-Output "INSUFFICIENT PAIRS"; exit 3 }
if ($code -ne 0) { Write-Output "REGRESS ERROR"; exit $code }
```

建议把 `regression.json` 作为 CI artifact 上传；先看退出码：1 时检查 `regressions`，3 时检查 `summary.paired` 和 `unpaired`。退出码 2 时请看 stderr，此时不一定生成报告。
