# 第二轮独立审计：字幕渲染实验（subs）

- 仓库：`<repo-root>`（提交 `c517bdf`）
- 审计角色：独立审计（第二轮交叉验证）
- 审计对象：`specs/08-subtitles.md`、`tools/gen_subs.py`、`tools/analyze_subs.py`、`results/demo/subs_*.json`、`tools/verify_all.py` 的 subs 相关断言与 reference 解析
- 所有重算与临时渲染均写入 `%TEMP%`；仓库内只新增本文件 `docs/verify-round2/multigen-audits-subs.md`

## 1. 结论摘要

1. **记录可复现**：6 条 `subs_*.json` 用 `verify_all` 的 `call_analyzer` / `compare_metrics` 逐条重算，**每条 55 个数值/bool 叶子，合计 330 个叶子，0 处 mismatch**；`validate_record` 全部 0 error / 0 warning。
2. **读数属实**：clean `all_clear`；时间偏移 +400.0 ms；位置 dx −505.0 / −424.0 px、margin dy −160.0 / −159.5 px；alpha ratio 0.4776；font fallback（Arial）命中，宽/高/ink 比 1.1788–1.1810 / 1.1071–1.1034 / 1.3814–1.4665。与 spec 08、README 第 32 行表格一致。
3. **reference 解析正确**：所有记录顶层 `ref = assets/subs/clean.mp4`，`resolve_reference` 返回 `record.ref` 指向的 `clean.mp4`；`call_analyzer` 对 `analyze_subs(path, ass_spec=None, ref=None)` 只填 `ref`，`ass_spec` 保持默认名义 `subs.ass`（避免用变体 ASS 当期望规格）。`build_registry(fast=False)` 自动发现 `subs → analyze_subs`。
4. **极性正确但文件名兜底不全**：`trigger_of` 下 `subs_true` 为 False，五个变体记录均为 True；但只有 `subs_true` 被 `classify_demo_name` 归为 `true`，其余 5 个文件名不含 `fake`/`shift`/`rigor`，`name_kind=None`，**demo-consistency 断言只覆盖 subs_true**。五个正例仅靠 `all_clear=false` 语义决定 trigger。
5. **重大负例缺口（P0）**：**完全没有字幕的视频（bg.mp4 对 clean.mp4）与缺第二段字幕的部分字幕视频都得到 `all_clear=True`**。原因是 `timing_shift`、position、opacity、font 指标只在 detected / differences 非空时计算（`tools/analyze_subs.py:457-485`），缺失 cue 不产生任何信号。spec 08 未记录这一限制，也没有此类 demo。
6. **字体缺失稳健性有限但符合 spec 声明**：`fake_font.mp4` 与 `ref_arial.mp4` SHA 完全相等（前缀 `EB992142B47886EB`，322079 B），`fake_font` 对 `ref_arial` 重算得 `all_clear`，说明 `font_fallback` 是“相对参考字形不同”而非缺字体检测器（spec 87/94 行已注明）。如果生成 clean 时 Microsoft YaHei 缺失，clean 会回退成 Arial，此时 clean 自身基线错误（spec 99 行已警示）；分析器只做视频对比、不检查字体环境，因此无法自证。
7. **分辨率鲁棒性**：在临时目录分别重渲染 1080p（1920×1080）与 480p（854×480）的同分辨率 clean + 五种变体，五种变体均触发预期信号（1080p 位置 dx 758/635 px、margin dy 240 px；480p 位置 dx 337/283 px、margin dy 106 px；时间均 +400 ms；alpha 0.4776/0.4757；font 宽比约 1.18），clean 自身 all_clear。阈值对 1080p/480p 的这些变体未失效，但位置容差 5 px 仍是 720p 绝对坐标；**分析器不校验 export 与 ref 的分辨率/帧率一致**，跨分辨率对比（1080p clean 对 720p clean）会误报 `position_shift` 与 `font_fallback`（dx 319.5/320.0、width_ratio 1.4972/1.5）。spec 109 行也承认 1080p/4K 归一化是待办。
8. **编码噪声余量**：把 clean 用 libx264 crf18 重编码后对 clean 重算仍 `all_clear`（最大 |dy|=0.5 px、height_ratio 偏差 0.0357、ink 比偏差 0.0032、RGB 差 ≤2），符合 spec 98 行“crf12 会抖 1–2 像素、阈值有余量”。

## 2. 重算证据

在 `%TEMP%\rt_subs_audit_main.py` 中导入 `tools/analyze_subs.py` 与 `tools/verify_all.py`，按 verify_all 的扫描路径调用：

```text
V.call_analyzer(AS.analyze_subs, export, ref=clean)
V.compare_metrics(record.metrics, fresh)   # tol = max(0.05, 2%)
```

输出：

| 记录 | ref 来源 | name_kind | trigger | 重算对比叶子 | mismatch |
|---|---|---|---|---|---|
| subs_alpha | record.ref → clean.mp4 | None | True | 55 | 0 |
| subs_font | record.ref → clean.mp4 | None | True | 55 | 0 |
| subs_margin | record.ref → clean.mp4 | None | True | 55 | 0 |
| subs_pos | record.ref → clean.mp4 | None | True | 55 | 0 |
| subs_time | record.ref → clean.mp4 | None | True | 55 | 0 |
| subs_true | record.ref → clean.mp4 | true | False | 55 | 0 |

`validate_record`：6 条均 `errs=[]`、`warns=[]`。`build_registry([], fast=False)` 返回 `subs: analyze_subs`。

关键实测值（cue0 / cue1，重算与记录一致）：

| 用例 | 输出 | 信号 | 关键读数 |
|---|---|---|---|
| subs_true | clean.mp4 | `[]`（all_clear=True） | active `[[15,60]]`；cue [15,45) / [45,60)，误差 0；每 cue `differences` 全 0 |
| subs_time | fake_time.mp4 | timing_shift | active `[[27,72]]`；detected cue0 27–57、cue1 57–72；start/end 误差 +400.0 ms ×4；其他差全 0 |
| subs_pos | fake_pos.mp4 | position_shift | dx −505.0 / −424.0 px；dy −0.5 / 0；宽比 1.0；高比 1.0357 / 1.0；ink 比 1.0008 / 1.0172 |
| subs_margin | fake_margin.mp4 | position_shift | center y 496.5；dy −160.0 / −159.5；dx 0 |
| subs_alpha | fake_alpha.mp4 | opacity_error | ratio 0.4776 / 0.4776；ink_luma 135.0 vs 255.0；主色 RGB 差约 −122；宽/高/ink 偏差 0.0056 / 0.0345 / 0.0343（< font 阈值，未误报） |
| subs_font | fake_font.mp4 | font_fallback | 宽比 1.1788 / 1.1810；高比 1.1071 / 1.1034；ink 比 1.3814 / 1.4665；center dy −1.5；opacity 1.0 |

SHA-256 独立核验：`clean.mp4` 与 `ref_msyh.mp4` 完全相等（前缀 `7AF75A7048927BE6`，319224 B）；`fake_font.mp4` 与 `ref_arial.mp4` 完全相等（前缀 `EB992142B47886EB`，322079 B），与 spec 第 87 行一致。记录中的 export/input SHA 也与实际文件一致。

## 3. 信号极性与阈值抽查

- `verify_all.trigger_of`（`tools/verify_all.py:434-455`）：positive keys 为 `all_clear` 等；subs 的四个问题信号（`timing_shift`、`position_shift`、`opacity_error`、`font_fallback`）True 即触发，`reference_used` 跳过，`all_clear = not issues`。因此 subs_true trigger=False、五个 fake trigger=True，与预期一致。注意文件名规则对 subs_alpha/font/margin/pos/time 返回 None（文件名不是 `subs_fake_*` 形式），**没有进入 demo-consistency 断言**。
- 阈值（analyzer 输出并写入记录）：timing 33.333 ms（±1 帧）；position 5.0 px；opacity 0.10；font 宽比 0.06、高比 0.06、ink 比 0.12。实测余量（720p）：时间 400 ms = 12× 容差；位置 505 px = 101×、160 px = 32×；透明度偏离 |1−0.4776| = 0.5224 = 5.2×；font 宽比偏离 0.181 = 3.0×、高度偏离 0.107 = 1.78×、ink 偏离 0.4665 = 3.9×。均有较宽余量，不存在贴阈值的脆判定。
- active 判据：bg-only 的 active_spans=[]，说明当前深色背景噪声没有越过 `peak-bg>25`，spec 96 行“背景必须无亮物”的假设成立；但这也正是“无字幕仍 all_clear”的前提。

## 4. 稳健性与缺口实测

在 `%TEMP%\rt_subs_missing` 生成：只保留第一条 Dialogue 的 `partial.ass`、纯 bg 引用、重编码 clean。

| 测试 | 视频 | ref | 结果 |
|---|---|---|---|
| 无字幕 | `assets/subs/bg.mp4` | clean.mp4 | signals 全 False，`all_clear=True`，issues=[]，active_spans=[]，两个 cue `detected=null` |
| 缺第二段字幕 | partial.mp4（仅 cue0） | clean.mp4 | cue0 命中且误差 0；cue1 detected=null；signals 全 False，`all_clear=True` |
| 干净内容再编码 | clean 转 libx264 crf18 | clean.mp4 | all_clear；最大 |dy|=0.5 px；height_dev 0.0357；ink_dev 0.0032；RGB 差 ≤2 |
| 跨分辨率 | 1080p clean | 720p clean | `position_shift` + `font_fallback`：dx 319.5/320.0、dy 328.5/329.0；宽比 1.4972/1.5，高比 1.5357/1.4828，ink 比 2.2878/2.352 |

**根因**（`tools/analyze_subs.py`）：`457-464` 的 start/end 误差只取 `c["detected"]` 非空者；`466-485` 的 position / opacity / font 偏差只累计 `diffs`（detected 与 reference 同时存在时才生成）。缺失 cue 不计入任何误差，于是 `issues=[]`。导出丢字幕或少一条事件会被判为 clean。建议新增 `missing_cues` 或 cue coverage 信号（任一 expected cue 无 detected，或 segments 与 reference 不一致即触发，且 `all_clear` 排除之），并在 spec 08 与 verify_all 演示数据里加入 bg-only、partial-cue 两类负例。

## 5. 分辨率实测

在 `%TEMP%\rt_subs_scale`（复制 bg.mp4 与全部 ASS）用 `ffmpeg -vf scale=W:H,ass=...` + libx264 crf12 重渲染 1080p 与 480p 的 clean/pos/time/margin/alpha/font 六种文件，逐对同分辨率 ref=clean 分析。

| 变体 | 1080p 读数 | 480p 读数 |
|---|---|---|
| clean | all_clear；detected 起点 [15,45)，spans [[15,60]] | all_clear；同模式 |
| time | timing_shift；起点 [27,57)，spans [[27,72]] | 同 720p；spans [[27,72]] |
| pos | position_shift；dx −758.0 / −635.0 | position_shift；dx −337.0 / −283.0 |
| margin | position_shift；dy −240.0 / −240.0 | position_shift；dy −106.0 / −106.0 |
| alpha | opacity_error；ratio 0.4776 / 0.4776 | opacity_error；ratio 0.4776 / 0.4757 |
| font | font_fallback；宽比 1.1791/1.1839，高比 1.1163，ink 比 1.4521/1.4354 | font_fallback；宽比 1.1849/1.1853，高比 1.1579，ink 比 1.4499/1.4121 |

结论：在这些变体的**同分辨率**比较下，当前阈值仍全部正确翻转（480p、1080p 亦然）；但位置阈值 5 px 的“1280×720 坐标”注释见 spec 63 行，跨分辨率误用会触发 `position_shift`/`font_fallback`。建议分析器显式校验 video 与 reference 的 width/height/fps，不等即报参数错误或单独 meta 信号，或按高度缩放位置容差并在 spec 标注。

## 6. 对 lead 的集成建议（优先级排序）

1. **P0：补“缺字幕/缺 cue”判据**。当前 bg-only、partial-cue 都 `all_clear`。在 `analyze_subs` 增加 `missing_cue`（或 coverage）信号，并在 verify_all 的 demo fixtures / 新记录（如 `subs_missing_*`）中覆盖；spec 08 的“判据”表增加该行。否则真实导出丢字幕后仍会被记为真导出。
2. **P1：让 subs_true 不再是自比较**。当前 `subs_true.json` 的 export == ref == clean.mp4，analyzer 直接把 ref 当帧源（`analyze_subs.py:373-376`），`all_clear` 在定义上必然成立，false-positive 验证力弱。建议在 verify_all 加一节用独立重渲染或稍损 clean（如 transcode crf18）与 clean 比较；或至少在 spec 注明该记录是“零差异自检”，真阴性由各 fake 反例和 harness 自造样例证明。注意 `ref_msyh` 与 clean 同 SHA，不能当独立基线。
3. **P1：文件名极性兜底不全**。`subs_alpha/font/margin/pos/time` 的 `classify_demo_name` 为 None，五个正例不参与 `demo-consistency`。建议改名为 `subs_fake_time` 等（或扩展 `classify_demo_name` 识别 `_fake` 及已知信号名），让 verify_all 的极性断言覆盖全部 subs 用例。
4. **P1：字体环境前置检查**。`font_fallback` 是相对参考的字形差，不是缺字体检测（spec 已写）；如果 clean 生成时 YaHei 缺失，基线会永久错。建议 gen_subs 生成前硬断言 `msyh.ttc` / `arial.ttf` 存在，并校验 clean SHA 与该记录的 SHA 一致（或记录字体文件哈希）；`analyze_subs` 输出中参考字体元数据不可得时给出警告。不要用 `font_fallback` 当缺字体取证。
5. **P2：分辨率保护**。analyzer 不校验 export/ref 分辨率一致；跨分辨率会误报 `position_shift` + `font_fallback`。建议加宽高/帧率一致检查（或按高归一化位置容差，实现 spec 109 行待办），并加跨分辨率负例。
6. **集成**：`tools/analyze_subs.py` 已被 verify_all 自动发现为 `subs` analyzer；仍需在 `tools/plugins.py`、`record.py --experiment` 增加 `subs` 选项（见 spec 106/113 行）。调用 `analyze_subs(...)` 时必须保持 `ass_spec=None`（名义 subs.ass）并传 `ref=assets/subs/clean.mp4`，否则时间偏移用例会假阴性（spec 70/91 行）。
7. **验证完整性**：本轮未运行 `python tools/verify_all.py` 主入口（它会重写 `results/demo/verify_report.json`，与“不改既有 tracked 文件”冲突）；改为在进程内调用其辅助函数核验 subs 部分。若需整仓 PASS 计数，请在允许重写 verify_report 的环境中运行。

## 7. 复现与临时文件

- `%TEMP%\rt_subs_audit_main.py`：重算 6 条记录、SHA、字体对照、bg-only、spec 关键字扫描（日志 `rt_subs_audit_main.log`）。
- `%TEMP%\rt_subs_scale.py`：1080p/480p 重渲染 12 个文件并分析（`rt_subs_scale.log`；产物 `%TEMP%\rt_subs_scale\`）。
- `%TEMP%\rt_subs_missing.py`：partial.ass / bg-only / crf18 重编码 / 跨分辨率测试（`rt_subs_missing.log`，`%TEMP%\rt_subs_missing\`）。
- `%TEMP%\rt_subs_registry.py`：`build_registry` 自动发现、`validate_record`、极性分类抽查。
- 这些临时文件均在 TEMP 下，不在仓库内；仓库内新增文件只有本报告。未改动共享 tools、assets、results/demo、README；`docs/verify-round2/` 原有他人审计文件保持不动。

## 8. 总体判定

- **记录真实性与可复现性：PASS**（330 叶子零漂移、schema 无误、reference 解析与 analyzer 调用正确）。
- **判据极性/阈值：PASS（对已覆盖五类变体）**，720p 读数与 spec/README 一致；1080p/480p 同类变体阈值仍成立。
- **稳健性：存在 1 个 P0 假阴性缺口（缺 cue / bg-only 被判 all_clear），以及文档已承认的限制（字体环境前提、分辨率归一化、文件名极性覆盖）**。
