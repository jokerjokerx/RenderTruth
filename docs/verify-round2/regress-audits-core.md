# 第二轮独立审计：核心三项实验与动态插件约定

- 审计人：regress-lab
- 仓库：`<repo-root>`，基线提交 `c517bdf`
- 日期：2026-12-16
- 范围：`specs/01-pseudo-4k.md`、`specs/02-fps.md`、`specs/03-color.md`、`tools/rtcommon.py`、`tools/analyze.py`、`tools/gen_assets.py`、`tools/plugins.py`、`tools/verify_all.py`、六份 core demo 记录
- 约束执行：未修改任何 tracked 文件；临时插件文件已删除并核对 `git status`
- 运行环境：Python 3.14.3，numpy 2.5.0，scipy 1.18.1，cv2 5.0.0；ffmpeg 在 PATH

## 1. 结论摘要

| 检查项 | 结果 |
|---|---|
| 六份记录 metrics 重算（对 stdout JSON 全叶比较） | 0 mismatch / 0 missing |
| input/export sha256 与记录比对 | 全部匹配 |
| pseudo4k 信号 | true=false；fake=true |
| fps 三条 signals | true 全 false；fake 全 true；三条阈值公式重算一致 |
| color 信号 | true=false；shift=true（mean 3.408 > 2.0） |
| 命名与极性约定（`classify_demo_name` + `trigger_of`） | 16 个用例全部 pass |
| 动态插件发现 | `%TEMP%` 外文件未发现；`tools/` 内临时 `analyze_rt_audit_in.py` 被发现、可加载、CLI rc=0、`verify_all` registry smoke PASS |
| 临时文件清理 | `CLEAN True`；`git status` 仅 `?? docs/verify-round2/`（本轮审计文档） |

## 2. 方法与复算结果

在仓库根目录逐份执行（`<export>` 取 `results/demo` 对应记录的 `export.file`；reference 取记录的 `input.file`）：

```powershell
python tools/analyze.py pseudo4k assets\pseudo4k\_true_export.mp4 --ref assets\pseudo4k\source_4k.mp4
python tools/analyze.py pseudo4k assets\pseudo4k\upscale_reference.mp4 --ref assets\pseudo4k\source_4k.mp4
python tools/analyze.py fps assets\fps\_true_60fps.mp4
python tools/analyze.py fps assets\fps\_fake_60fps.mp4
python tools/analyze.py color assets\color\source_bars.mp4 --ref assets\color\source_bars.mp4
python tools/analyze.py color assets\color\_shifted.mp4 --ref assets\color\source_bars.mp4
```

六次 CLI 均 `rc=0`、stderr 为空。将记录 `metrics` 与重算 stdout 递归逐叶比较（bool 严格比较；数值判定口径与 `verify_all.compare_metrics` 一致，`tol = max(0.05, 0.02 * max(|a|, |b|))`）：

| 记录 | experiment | 比较叶数 | mismatch | 关键读数（recorded == fresh） |
|---|---|---:|---:|---|
| pseudo4k_true | pseudo4k | 15 | 0 | `hi_deficit_vs_ref_db` 0.0；信号 false |
| pseudo4k_fake | pseudo4k | 15 | 0 | `hi_deficit_vs_ref_db` -15.17；信号 true |
| fps_true | fps | 34 | 0 | `repeat_token_ratio` 0.0084，`effective_content_fps` 59.5，`non_monotonic_token_steps` 0；三条信号 false |
| fps_fake | fps | 94 | 0 | `repeat_token_ratio` 0.5126，`effective_content_fps` 29.5，`non_monotonic_token_steps` 60；三条信号 true |
| color_true | color | 232 | 0 | `mean_dE2000_vs_ref` 0.0，`max_dE2000_vs_ref` 0.0；信号 false |
| color_shift | color | 232 | 0 | `mean_dE2000_vs_ref` 3.408，`max_dE2000_vs_ref` 5.148；信号 true |

记录中的 sha256 也与磁盘文件重新计算的 sha256 全部一致（input 与 export 均比对；`color_true` 的 input 与 export 同为 `source_bars.mp4`）。关键字段出处：

- `results/demo/pseudo4k_true.json:56`、`:58`；`results/demo/pseudo4k_fake.json:56`、`:58`
- `results/demo/fps_true.json:71`–`75`、`:96`–`98`；`results/demo/fps_fake.json:71`–`75`、`:157`–`159`
- `results/demo/color_true.json:464`–`467`；`results/demo/color_shift.json:464`–`467`

审计执行脚本放在 `%TEMP%\rt_audit\audit_core.py`（未写入仓库）。

## 3. 信号阈值、极性与命名核对

- **pseudo4k**：`tools/analyze.py:209` 定义为 `hi_deficit_vs_ref_db < -10.0`；`tools/verify_all.py:263`–`282` 断言 true 信号为 False、fake 信号为 True、true−fake 的 deficit 差 ≥ 10 dB。实测 true 0.0 / false，fake -15.17 / true，gap 15.17 dB，与断言吻合。
- **fps**：`tools/analyze.py:293`–`299` 三条信号分别对应 `repeat_token_ratio > 0.05`、`effective_content_fps < 0.9 * nominal`、`non_monotonic_token_steps > 0`。true（0.0084、59.5、0，nominal 60.0）三条全 false；fake（0.5126、29.5、60）三条全 true。独立按公式重算两遍均为 `FPS_SIGNAL_FORMULA_EQ True`，反转确认。
- **color**：`tools/analyze.py:347` 定义为 `mean_dE2000_vs_ref > 2.0`；`tools/verify_all.py:340`–`350` 断言 true False、fake True、fake mean > 2.0。实测 true 0.0 / false，shift 3.408 / true（max 5.148）。
- **命名约定**：`tools/verify_all.py:421`–`431` 的 `classify_demo_name` 对 9 个样例全部通过：`pseudo4k_true`→true、`pseudo4k_fake`→fake、`pseudo4k_shift`→fake、`pseudo4k_rigor`→fake、`fps-swap_true`→true、`fps_swap_fake`→fake、`color_true_copy`→true、`mixed_true_fake`→None、`pseudo4k`→None。
- **触发极性**：`tools/verify_all.py:434`–`455` 的 `trigger_of` 7 个用例全部通过：pseudo4k true=false、fake=true；positive_keys（`all_clear` 等）为 True 时触发=False、为 False 时触发=True；fps 无 signals 的 fallback（`repeat_token_ratio=0.2`）触发=True；color true 信号 false→触发=False。六份真实记录的 `classify_demo_name` + `trigger_of` 组合也全部符合 `*_true` 不触发、`*_fake`/`*_shift` 触发的规则。
- **覆盖观察（未改代码）**：`section_fps` 只直接断言 `repeat_token_ratio` 和 `effective_content_fps` 读数（`tools/verify_all.py:303`–`319`），没有在生成段直接断言那三条 bool；三条 bool 目前靠记录重算的字典比较及 `trigger_of` 间接覆盖。若要更严格，可补三条显式信号断言。

## 4. 动态插件约定审计

插件发现机制在 `tools/plugins.py:17`、`:21`–`:33`：`TOOLS = Path(__file__).resolve().parent`，`discover(kind)` 只 glob `TOOLS` 下的 `<kind>_*.py`；`analyzer_experiments()` 返回 `BUILTIN + extra`。因此 `%TEMP%` 中的文件不会被发现。

实际执行结果（临时文件随后删除）：

```text
OUTSIDE_DISCOVERED False
OUTSIDE_EXPERIMENTS False
INSIDE_DISCOVERED True
INSIDE_EXPERIMENTS True
LOAD True {'ok': True, 'signals': {'probe_issue': True}}
CLI 0 '{\n  "ok": true,\n  "signals": {\n    "probe_issue": true\n  }\n}' ''
REGISTRY_ROWS 4 HIT ["{'case': 'analyzer-smoke:analyze_rt_audit_in.py', 'expected': 'import 成功且 analyze_* 可调用', 'got': 'OK: analyze_rt_audit_in', 'status': 'PASS', 'detail': 'experiment=rt_audit_in'}"]
GIT '?? docs/verify-round2/\n'
CLEAN True
```

结论：临时放到 `%TEMP%` 的 `analyze_rt_audit_out.py` 不可见；临时放到 `tools/` 的 `analyze_rt_audit_in.py` 被 `discover`、`analyzer_experiments` 发现，`plugins.load_analyzer` 可加载，`python tools/analyze.py rt_audit_in dummy.mp4`（动态分支见 `tools/analyze.py:353`–`374`）返回 rc=0，`tools/verify_all.py` 的 `build_registry` 也登记了 smoke PASS 行。清理后 `tools/analyze_rt_audit_in.py` 不存在、`__pycache__/analyze_rt_audit_in*` 已删除，`git status` 仅显示未跟踪的 `docs/verify-round2/`。

## 5. 说明与建议

- 为不改动 tracked 文件，本次没有运行 `tools/verify_all.py` 全量流程（它会重新编码素材并重写 `results/demo/verify_report.json`）；替代做法是按其比较口径对现有导出重跑 `tools/analyze.py` 并核对断言。六份记录的 input/export sha256 与磁盘文件全部匹配，说明记录与当前 assets 一致。
- `tools/gen_assets.py`、`tools/rtcommon.py` 只读检查；未重建 assets。
- 建议（给 lead，均未在本次修改）：在 `section_fps` 补三条 bool 信号的直接断言，避免只靠 `trigger_of` 间接覆盖；`tools/plugins.py` 的发现路径目前固定为 `tools/`，本轮按该约定验证通过，如无新增外部目录需求可保持。

