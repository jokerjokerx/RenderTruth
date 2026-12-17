# 版本回归模块独立审计（第二轮）

- 审计对象：`<repo-root>`；HEAD `c517bdfbaf77f3da5f549f748e43494b5600de6d`（分支 `main`）
- 审计范围：`specs/09-version-regression.md`、`tools/regress.py`、`docs/regression-demo/`（`build_demo.py`、`thresholds.json`、三组 fixtures 与 reports）、`results/demo/regression_demo.json`、README 的版本回归条目
- 方式：只读审计；三组夹具用 `tools/regress.py` 直接重跑，所有输出写到 `%TEMP%\rt-regress-audit2`；不运行会重写仓库内报告的 `build_demo.py`；不修改既有 tracked 文件，不 commit/push。本报告是唯一入仓新增文件。
- 环境：Windows 11，Python 3.14.3；无需 FFmpeg
- 结论：**通过（0 阻断项）**。三组夹具退出码为 1 / 0 / 0，归一化后的完整 JSON 报告与仓库内既有报告逐字段相等。阈值默认逻辑、AND 越阈、`unthresholded`、名称启发式、`ignore`/`info`、`worst_patch`、嵌套路径、fallback 配对、异常退出码均符合 spec 09。仅有 1 个非阻断退出码缺口和 2 个文档/扩展备注，见第 5 节。

## 1. 审计输入指纹

审计前读取的文件与 SHA-256（审计前后未改动）：

| 文件 | SHA-256 |
|---|---|
| `tools/regress.py` | `ccdba24ba7c5f4ba079e109143866d5df8f27993fb1dac328951ac5d0b64b3b4` |
| `specs/09-version-regression.md` | `a0b57a913669d518a2de727d082ee22de40f8deb49e50fc361c287015a716914` |
| `docs/regression-demo/build_demo.py` | `1f0acab1f83f5d28f2adada496f400955e77a0296b0803ad94bbcb55638ddee8` |
| `docs/regression-demo/thresholds.json` | `2a98652cd6bb00e84c2b4b14cec1e14ede605e543816c64fe69d03ecd2b388f7` |
| `results/demo/regression_demo.json` | `3b942bed2d2d21605174904a31259848138bc69f12b63561b5b6660cc85b2586` |
| `docs/regression-demo/reports/fixture1_signal_flip_and_metric.json` | `124fd258811b47434f7956fd0bd3d91f25f45f5149cdb4d01b13ead2adbac4c2` |
| `docs/regression-demo/reports/fixture2_small_drift.json` | `9062206a30078998610fe9555b6646f013104c899303104e65d08f45c83505f9` |
| `docs/regression-demo/reports/fixture3_unpaired.json` | `8cdccc7653265e37668981f541c342cda18e238fa1ef985ce799314f0316baa1` |

工作区状态：审计前 `git status --short` 仅显示未跟踪的 `docs/verify-round2/`（本轮审计报告目录）；`git diff --exit-code` 为 0，既有 tracked 文件无改动。

## 2. 三组夹具重跑结果

命令模板（逐组执行，`--out` 指向 `%TEMP%\rt-regress-audit2\<name>.json`）：

```powershell
python tools/regress.py --old docs/regression-demo/fixtures/<name>/old/record.json `
  --new docs/regression-demo/fixtures/<name>/new/record.json `
  --thresholds docs/regression-demo/thresholds.json --out "$env:TEMP\rt-regress-audit2\<name>.json"
```

| 夹具 | 退出码（预期） | valid old/new | paired | unpaired | regressions | signal / numeric | verdict | 回归 path |
|---|---:|---:|---:|---:|---:|---:|---|---|
| `fixture1_signal_flip_and_metric` | **1**（1） | 1 / 1 | 1 | 0 | 2 | 1 / 1 | regression | `signals.colour_shift_vs_ref_gt2`、`mean_dE2000_vs_ref` |
| `fixture2_small_drift` | **0**（0） | 1 / 1 | 1 | 0 | 0 | 0 / 0 | ok | — |
| `fixture3_unpaired` | **0**（0） | 1 / 1 | 0 | 2 | 0 | 0 / 0 | ok | — |

补充观察：

- 三次运行的 stderr 均为空；stdout 为可读表。
- fixture1 表头与回归节：`pairs: 1 ... verdict: REGRESSION`，`REGRESSION numeric mean_dE2000_vs_ref 0.3 -> 3.4 ... abs>2`，`REGRESSION signal signals.colour_shift_vs_ref_gt2 False -> True`。
- fixture2 的 `custom_metric` 行为：`OK numeric custom_metric 1 -> 1.03 ... abs>0.1&rel>5% [unthresholded]`；阈值对象中 `source="default"`、`unthresholded=true`。数值漂移均在阈值内，`custom_score` 列在 `info`（`configured as info; not gated`）。
- fixture3：`pairs: 0 unpaired: 2 regressions: 0 verdict: OK`；unpaired 两侧为 `new` 和 `old`，export 分别为 `demoeditor_export_v2.mp4` 和 `demoeditor_export.mp4`；没有 pair，因此数值大漂移和 signal `False -> True` 均未被判回归。
- 三份临时报告与仓库内 `docs/regression-demo/reports/*.json` 在去掉易变的 `generated_at` 以及 `old`/`new` 参数字符串后，**完整结构逐字段相等**（0 差异）。
- 复核 `results/demo/regression_demo.json`：`schema=1`、`tool="tools/regress.py"`、`thresholds_file="docs/regression-demo/thresholds.json"`、`summary={"fixtures":3,"passed":3,"all_passed":true}`；三个 fixture 的 `exit_code/expected_exit/passed/problems` 分别为 `1/1/true/[]`、`0/0/true/[]`、`0/0/true/[]`，内嵌 report 的 summary 与仓库内报告一致。
- spec 09 的夹具表、`docs/regression-demo/README.md`、根 README 第 33 行（版本回归实验）所述行为与实测一致。根 README 第 9 行是“同类信息散落”的背景说明，不含可执行断言；实际入口说明见根 README 第 102 行及第 125 行。

## 3. 阈值默认逻辑与额外边界输入

全部输入位于 `%TEMP%\rt-regress-audit2\boundary\` 与 `boundary_extra\`。前六组（A–F）由临时断言脚本运行，**19/19 断言通过**；G–K 为补充运行，结果如下。

| 用例 | 构造 | 实测结果 |
|---|---|---|
| A `A_signal_flip_only` | 无阈值文件；`x: 1.0 -> 1.05`（阈值内），`signals.s: false -> true` | exit **1**，regressions=1（`signals.s`），signal=1、numeric=0；`x` 为 `ok` 且 `source=default, unthresholded=true`。signal 翻转独立触发回归。 |
| B `B_signal_improved` | 无阈值文件；`x: 1.0 -> 1.05`，`signals.s: true -> false` | exit **0**，`signals.s` 为 `improved`，regressions=0；improved 不触发退出码 1。 |
| C `C_defaults_and_ignores` | 无阈值文件；混合指标（见下） | exit **1**，回归路径恰为 `foo`、`other_dB`、`deltaE_foo`；`probe` 子树与 `worst_patch` 均未出现在 results/info；`thresholds.file=null`。 |
| D `D_missing_metrics` | new 记录缺少顶层 `metrics` 键 | exit **2**；stderr 为 `regress.py: error: no usable schema=1 records under ...\new\record.json`；无 traceback，未写 report。 |
| E `E_metric_only_one_side` | old 有 `only_old`、new 有 `only_new`；共同 `shared: 1.0 -> 1.05` | exit **0**，paired=1，regressions=0；`results` 仅含 `shared`，`only_new`/`only_old` 仅列 `info`（`only in new`/`only in old`）。 |
| F `F_threshold_file` | 自定义阈值：`metrics.z` 仅 `rel=0.1`，`default.abs=0.05`、`default.rel=0.01`，`ignore=["ignored"]`，`info=["noted"]`；`z: 100 -> 111` | exit **1**，唯一回归 `z`（`rel=0.11 > 0.1`，`abs=null`）；`ignored` 不出现在 results/info；`noted` 仅列 `info`。rel-only 阈值生效。 |
| G `G_nested_path_and_signal` | `patches[1].dE2000_vs_ref: 1.0 -> 3.5`，`signals.nested.ok: false -> true` | exit **1**，回归路径为 `patches[1].dE2000_vs_ref` 与 `signals.nested.ok`；嵌套列表下标报告正确，嵌套 bool signal 被识别。 |
| H `H_sha_changed_fallback` | 同 input/export basename、不同 sha（`a*64` vs `b*64`），`x: 1.0 -> 1.2` | exit **1**；`match="fallback_names"`，warnings 同时含 `input_sha_changed: same input name, different source content` 与 `matched by fallback_names (input/export basenames), not by sha`。 |
| I `I_bad_thresholds` | 阈值 `metrics.x = "nope"` | exit **2**；stderr 为 `regress.py: error: metrics.x: expected number or object, got str`；无 traceback。 |
| J missing path | `--old %TEMP%\...\nope_old` | exit **2**；stderr 为 `regress.py: error: path does not exist: ...`；无 traceback。 |
| K `K_skip_bad_json` | new 目录中有效记录旁有一个非法 JSON `broken.json` | exit **0**；正常配对且 regressions=0；`info.skipped_files` 列出 `broken.json` 及解析错误。 |

用例 C 的逐项验证（覆盖默认逻辑、名称类和忽略规则）：

- `foo: 1.0 -> 1.2`：回退 `thresholds.default`；`abs=0.1, rel=0.05`，`abs_delta=0.2 > 0.1` 且 `rel=0.2 > 0.05`（AND）→ 回归；报告标 `source=default, unthresholded=true`。
- `bar_abs_only: 100 -> 100.2`：abs 超 0.1 但 rel 仅 0.002，未同时超 rel → 不回归（AND）。
- `baz_eq_abs: 10 -> 10.1`：abs 恰为 0.1，按严格 `>` 不回归。
- `qux_zero_old: 0 -> 0.2`：`rel=null` 且 `rel_undefined=true`；默认阈值要求 abs+rel 两者，故不回归。与 spec 第 50、71、100 行一致。
- `hi_psnr_db: 30 -> 30.49`（0.49 < 0.5）不回归；`other_dB: 5 -> 5.51`（0.51 > 0.5）回归，`source=name_class, matched=psnr_db`。
- `mean_dE2000_vs_ref: 1 -> 2.9`（1.9 < 2.0）不回归；`deltaE_foo: 1 -> 3.01`（2.01 > 2.0）回归，`source=name_class, matched=delta_e`。
- `probe` 对象内 `width`/`bit_rate` 虽大幅变化但整棵子树被忽略；数值型 `worst_patch: 10 -> 999` 也因 `DEFAULT_IGNORE_LEAVES` 被忽略，均未出现在 results/info。

## 4. 与 spec 09 的逐项对照

| spec 条款（行） | 代码/实测 | 结论 |
|---|---|---|
| 配对主键与 basename 归一化（40） | `basename()` 处理 `\`→`/`、trim、取最后一段并小写；sha256 优先（`input_selector`） | 一致 |
| 同键保留最新 `captured_at`/`id`，其余列 `duplicates`（41） | `index_side()` 按 `(captured_at, id)` 字符串序保留最新 | 一致（本轮未构造重复键；代码审读） |
| 先 exact，再唯一 fallback（42） | `find_pairs()` 先交集 exact，再用 fallback key 且两侧恰好各 1 条；H 实测 warning | 一致 |
| 单侧列 `unpaired` 且不判回归（43、88） | fixture3 实测 exit 0；E 的一侧指标仅列 info | 一致 |
| 递归数值叶子、跳过 bool/非有限值（44） | `walk_numbers()` 先排除 bool，`isfinite` 过滤；G 实测列表路径 | 一致 |
| `probe` 子树、`signals`、ignore、默认噪声叶子不参与门控（44） | `probe` 按路径分段忽略；`signals` 顶层跳过；C 实测 probe/worst_patch | 一致 |
| 阈值解析顺序：metrics → 名称类 → default（66–69） | `resolve_threshold()` 按配置插入序首次匹配，再名称类，再 default；C 实测 | 一致 |
| metrics 支持完整 path/叶子/fnmatch；数字等价 `{abs}`（65、50–61） | `resolve_threshold()` 同时匹配 path/leaf 的 fnmatch；`normalize_threshold()` 支持数字和 dict | 一致；F 验证 rel-only |
| 默认 abs=0.1、rel=0.05，回退时 `unthresholded=true`（69、72） | C 实测 `source=default` 与标记；阈值文件为空时报告 `thresholds.file=null` | 一致 |
| abs+rel AND；单维只看单维；严格 `>`（71） | `threshold_crossed()`；C 的 foo/bar/baz 验证 | 一致 |
| old=0 时 rel=null 并标 `rel_undefined`（50、100） | C 的 `qux_zero_old` 验证 `rel_undefined=true` | 一致 |
| numeric 双向判定（73） | `abs(delta)` 与 abs(old)；H/G 只测正向，代码为对称绝对差 | 一致 |
| signal：False→True 回归；True→False improved；单侧 info（81） | A/B 实测，D/E 不涉及 signal | 一致 |
| pair/global verdict、summary 九项、顶层字段（82、86–88） | 三组 report 与临时报告字段齐全；schema=1、tool、generated_at、old/new、thresholds、pairs、unpaired、regressions、duplicates、info.skipped_files 均在 | 一致 |
| 退出码 0/1/2 与 CI 语义（104–112） | 夹具 1/0/0；D/I/J 为 2；无 stderr traceback（除第 5 节 --out 缺口） | 一致；有 1 处输出错误边界缺口 |
| `--json-only` 纯 JSON、默认人读表（38、112） | 用 fixture2 执行 `--json-only`，stdout 可直接 `json.loads`（schema=1、verdict=ok），stderr 空 | 一致 |
| `worst_patch`（“WOR”）的 reported path | 实际 `color_true.json`/`color_shift.json` 的 `metrics.worst_patch` 是字符串（`purple`/`teal`），数值遍历自然跳过；代码还将其列入 `DEFAULT_IGNORE_LEAVES`（76 行）。C 验证数值型 `worst_patch` 不产生任何 reported path | 与 spec 的“默认噪声叶子不参与门控”一致 |

## 5. 发现与建议（均非阻断）

1. **`--out` 不可写时未转成退出码 2。** 用 `--out <一个已存在文件>\report.json` 复现：`out.parent.mkdir()` 抛 `FileExistsError`，脚本输出 traceback 并返回 **exit 1**。CI 会把它误判为“检测到回归”（exit 1），而按 spec 的语义它属于基础设施/配置错误，应返回 2。建议在 `main()` 的 `--out` 写入段捕获 `OSError`，打印 `regress.py: error: ...` 并返回 2（或在文档中明确输出错误不在 0/1/2 退出码契约内）。这是本轮唯一的行为缺口。
2. **spec 09 未列出 `DEFAULT_IGNORE_LEAVES` 的具体名单。** 代码默认忽略叶子包含 `probe`、`signals`、`tokens_first16`、`missing_tokens`、`token_range`、`got_rgb`、`nominal_rgb`、`ref_rgb`、`dRGB_vs_nominal`、`worst_patch`；spec 仅以“默认噪声叶子”概括。建议把名单写入 spec 或在 spec 引用 regress.py 的常量，避免未来新增指标被静默忽略时无从查询。
3. **信号遍历仅支持顶层 `metrics.signals` 下的 dict bool 叶子。** 若未来 schema 在别的键下再嵌 `signals` 对象，其数值叶子会按普通 numeric 比较；list 中的 bool 信号也不会被 `walk_signals()` 遍历。当前夹具/真实记录的信号均为顶层 dict，无影响，属于扩展性提示。

其他备注：`docs/regression-demo/build_demo.py` 会重写 tracked 的 `thresholds.json`、fixtures、reports 和 `results/demo/regression_demo.json`（至少 `generated_at` 会变）。本轮为保持既有 tracked 文件不动，未执行它，而是直接重跑 `tools/regress.py` 并把 `--out` 写到 `%TEMP%`；这与 `build_demo.py` 使用的调用参数等价，且归一化报告与仓库产物完全相等。若将来在 CI 里运行 `build_demo.py` 并希望工作区保持干净，建议先复制到临时目录或在运行后校验 `git diff --exit-code`。

## 6. 验证证据位置

- 三组夹具临时报告与 stdout/stderr：`<TEMP>\rt-regress-audit2\fixture*.json`、`fixture*.stdout.txt`、`fixture*.stderr.txt`
- 边界用例输入、报告与脚本：`<TEMP>\rt-regress-audit2\boundary\`、`boundary_extra\`、`boundary_test.py`、`boundary_extra.py`、`compare.py`
- 这些文件仅在 `%TEMP%`，未加入仓库；系统清理临时目录后可按本报告第 2、3 节的字段/路径重建。

**最终判定：通过。** 三组夹具与所有断言符合 spec 09；建议仅针对 `--out` 写失败的退出码缺口和默认忽略名单的文档补充，不要求修改本轮已验收的判定逻辑。
