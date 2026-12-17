# 08 · 字幕渲染真实性（时间轴 / 位置 / 透明度 / 字体）

**问题**：导出时字幕的时间轴、位置、字体、透明度是否真的按规格渲染？还是时间窗口偏移、锚点错误、透明度漂移、缺字体回退到别的字形？

## 素材

`assets/subs/`，由 `python tools/gen_subs.py all` 生成：

| 文件 | 作用 |
|---|---|
| `bg.mp4` | 1280×720、30fps、2.5s（75 帧）的深色纹理背景，libx264 crf 12；字幕带（y≥0.40H）内没有亮物 |
| `subs.ass` | 规格真值：Microsoft YaHei 48、`Alignment=2`（底部居中）、`MarginV=40`、`PrimaryColour=&H00FFFFFF`、`OutlineColour=&H00000000`、`Outline=2`、`Shadow=1` |
| `source.srt` | 同一时间窗的 SRT 交换参考（可选，不参与烧录） |
| `subs_time.ass` | 两段时间窗整体 +0.4s |
| `subs_pos.ass` | `Alignment` 从 2 改成 1（底部左对齐） |
| `subs_margin.ass` | `MarginV` 从 40 改成 200 |
| `subs_alpha.ass` | `PrimaryColour` 从 00FFFFFF 改成 80FFFFFF（约 50% 不透明） |
| `subs_font.ass` | `Fontname` 指定不存在的 `RTNoSuchFontXYZ`，触发 libass 回退 |
| `subs_partial.ass` | 只保留第一条 cue（第二条被删掉） |
| `ref_arial.ass` | `Fontname=Arial`，作为另一种字形的参考基线 |

`subs.ass` 的默认样式：Microsoft YaHei、字号 48、PlayRes 1280×720、Alignment=2、MarginV=40、PrimaryColour `&H00FFFFFF`、OutlineColour `&H00000000`、Outline=2、Shadow=1。字幕事件：

- 0.50–1.50s：`RT-SUB-01`
- 1.50–2.00s：`RT-SUB-02 SECOND`

真值“干净导出”是 `clean.mp4`（`ffmpeg -vf ass=subs.ass` 烧录进 bg.mp4）。变体假导出是 `fake_time.mp4`、`fake_pos.mp4`、`fake_margin.mp4`、`fake_alpha.mp4`、`fake_font.mp4`、`fake_partial.mp4`（少一条 cue）；`fake_nosubs.mp4` 不带着色器、整条字幕轨丢失；`ref_arial.mp4` 是 Arial 参考。除 `fake_nosubs.mp4` 外所有导出均为 1280×720、30fps、75 帧、libx264 crf 12、yuv420p、BT.709（`fake_nosubs.mp4` 仅不加字幕滤镜，其余参数相同）。烧录时的工作目录是 `assets/subs`，命令示例：

```powershell
ffmpeg -y -i bg.mp4 -vf ass=subs_time.ass -frames:v 75 -r 30 `
  -c:v libx264 -preset fast -crf 12 -pix_fmt yuv420p `
  -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv -an fake_time.mp4
```

字体依赖：`C:\Windows\Fonts\arial.ttf` 与 `msyh.ttc`，生成前用 `Test-Path` 确认；缺任意一个时对应参考或真值不可用。

## 步骤

1. 生成素材与变体：`python tools/gen_subs.py all`（只重建背景或字幕用 `bg`、`ass`）。
2. 单文件分析：

```powershell
python tools/analyze_subs.py --video assets/subs/fake_time.mp4 `
  --ass assets/subs/subs.ass --ref assets/subs/clean.mp4
```

3. 生成全部结果：`python tools/analyze_subs.py --record`，写 `results/demo/subs_*.json`。schema 与 `record.py` 一致（`schema=1`、`experiment="subs"`）。
4. `analyze_subs(path, ass_spec=None, ref=None)` 的流程：
   - 解析 ASS 的第一个 Style 和所有 Dialogue（去掉 `{\...}` 覆盖标签），得到期望 cue 时间窗；
   - 用 `ffmpeg` 输出 rawvideo rgb24，逐帧分析；
   - ROI 取画面底部 60%（`y≥0.40H`）。每帧在 ROI 上取亮度中位数 `bg` 和 p99.95 `peak`；
   - `peak-bg>25` 且 mask 像素足够时，该帧 active；
   - mask 阈值 `bg+0.35*(peak-bg)`；列、行各至少有 2 个 mask 像素才参与 bbox；ink 阈值 `bg+0.70*(peak-bg)`；
   - 用 mask 内 p90 亮度作 `ink_luma`，用 ink 区中位 RGB 作主色；
   - active 帧按间隔、宽度跳变（>12%）、ink 像素比跳变（>1.20）切成 cue 段，用段中间帧作代表；
   - 期望帧号：`ceil(start_s*fps-1e-6)` 到 `ceil(end_s*fps-1e-6)-1`；时间误差=（检出帧-期望帧）/fps×1000；
   - 与参考视频的同序 cue 比较 bbox 中心、尺寸、ink 像素、ink 亮度与主色。

## 指标与阈值

| 信号（`signals` 字段） | 含义 | 判据 | 阈值 |
|---|---|---|---|
| `missing_cue` | 期望的 cue 未在导出中检出（字幕轨丢失、整段缺失） | 检出 cue 数 < 期望 cue 数 | **任意缺失**（要求 coverage=1.0；`checks.cues` 给出 expected/detected/missing/coverage） |
| `timing_shift` | 字幕出现或消失时间不对 | 任一 cue 的 start/end 误差绝对值超过 1 帧 | **33.333 ms**（30fps 一帧） |
| `position_shift` | bbox 中心相对参考偏移 | `max(|dx|,|dy|)` 超过 5 px（1280×720 坐标） | **5.0 px** |
| `opacity_error` | 文字亮度或透明度漂移 | 任一 cue 的 `opacity_ratio` 对 1 的偏离超过 0.10 | **0.10**（相对参考） |
| `font_fallback` | 字形与名义参考不同 | 宽度比偏差 >0.06 或高度比偏差 >0.06 或 ink 像素比偏差 >0.12 | **0.06 / 0.06 / 0.12** |

- `opacity_ratio = (det.ink_luma - det.bg_luma) / (ref.ink_luma - ref.bg_luma)`。
- `issues` 位于 `metrics.issues`（单次分析器输出中与 `signals` 同级）；`signals` 只保留布尔字段，`all_clear = (issues == [])`；`reference_used=true` 表示已和 `clean.mp4` 对比。本实验所有用例都带 reference。检出数为 0（整条字幕轨/两条 cue 全缺）时，`timing_shift/position_shift/opacity_error/font_fallback` 无法计算、均为 false，只有 `missing_cue=true` 兜底。
- 时间容差就是 ±1 帧（33.333ms）。clean 的误差为 0，不触发。
- 分析器默认期望规格是名义 `assets/subs/subs.ass`。检测时间偏移时必须把名义 `subs.ass` 传给 `ass_spec`，不能传 `subs_time.ass`，否则期望时间窗也跟着偏移，出现假阴性。



## 判定与实测

全部真实运行，结果见 `results/demo/subs_*.json`。

| 用例 / 文件 | 输出 | 期望信号 | 实测信号 | 关键读数（cue0 / cue1） | 结论 |
|---|---|---|---|---|---|
| 真导出 `subs_true.json` | `clean.mp4` | 无 | `[]`（all_clear） | active `[[15,60]]`；cue0 15–45、cue1 45–60；误差 0/0 ms；相对参考差全为 0；ink_luma 255；中心 (637.0,656.5) / (640.5,656.0) | 正确 |
| 时间偏移 `subs_time.json` | `fake_time.mp4` | `timing_shift` | `["timing_shift"]` | active `[[27,72]]`；cue0 27–57、cue1 57–72；四个误差全 **+400.0 ms**；中心、尺寸、透明度相对 clean 均为 0 | 命中 |
| 位置错误 `subs_pos.json` | `fake_pos.mp4` | `position_shift` | `["position_shift"]` | center dx **−505.0 / −424.0 px**；dy −0.5 / 0；尺寸比 1.0；ink 比 1.0008 / 1.0172 | 命中 |
| MarginV 错误 `subs_margin.json` | `fake_margin.mp4` | `position_shift` | `["position_shift"]` | 中心 cy 496.5 对 656.0 / 656.5，dy **−160.0 / −159.5 px**；dx 0；无时间误差 | 命中 |
| 半透明 `subs_alpha.json` | `fake_alpha.mp4` | `opacity_error` | `["opacity_error"]` | opacity_ratio **0.4776 / 0.4776**；ink_luma **135.0** 对 255.0；主色相对 clean 约 −122；字宽、高、ink 比偏差最大 0.0056 / 0.0345 / 0.0343，未误报 font | 命中 |
| 缺字体 `subs_font.json` | `fake_font.mp4` | `font_fallback` | `["font_fallback"]` | 宽比 **1.1788 / 1.1810**、高比 **1.1071 / 1.1034**、ink 像素比 **1.3814 / 1.4665**；中心 dy 只有 −1.5 px；opacity_ratio 1.0 | 命中 |
| 无字幕 `subs_fake_nosubs.json` | `fake_nosubs.mp4` | `missing_cue` | `["missing_cue"]` | active `[]`；expected 2 / detected 0 / missing 2 / coverage **0.0**；其余四项 false | 命中（修前的 P0 假阴性） |
| 缺一条 cue `subs_fake_partial.json` | `fake_partial.mp4` | `missing_cue` | `["missing_cue"]` | active `[[15,45]]`；expected 2 / detected 1 / missing 1 / coverage **0.5**；四条内容信号 false | 命中 |

字体回退附证：`fake_font.mp4` 与 `ref_arial.mp4` 的 SHA-256 完全相同，为 `EB992142B47886EB55A3EF21CD12666ADBF016DB352DABFCD0F27629397AA9CB`，说明 libass 把不存在的 `RTNoSuchFontXYZ` 回退成了 ArialMT。与 clean 相比，fake_font 的 cue0/cue1 尺寸分别是 211/411×31/32，而名义 YaHei 为 179/348×28/29。`ref_arial.mp4` 相对 `clean.mp4` 也会命中 `font_fallback`，因此该信号只表示“字形与名义字体参考不一致”，不单独证明字体缺失，需要配合 SHA 对比或显式 Arial/YaHei 参考来看回退。

## 已知陷阱

- **期望规格不要传错**：检测时间偏移时 `ass_spec` 必须用名义 `subs.ass`，参考用 `clean.mp4`；传 `subs_time.ass` 会把期望时间窗也移动，测得误差 0，产生假阴性。
- **30fps 的帧边界**：0.50s=15 帧、1.50s=45 帧、2.00s=60 帧。期望结束帧用 `ceil` 后作为 exclusive，所以 clean 的 cue 段是 `[15,45)`、`[45,60)`；允许 ±1 帧（33.333ms）。若按 `int` 舍入会差一帧甚至持续一帧误报。
- **透明度**：libass 的 `PrimaryColour` 高字节是透明度，`&H80` 表示约 50% 不透明。实测 ratio=0.4776 而不是 0.5000，原因是 limited-range 与有损编码。所以不要用绝对亮度，且容差 0.10 不能设得太小。
- **font_fallback 不是缺字体检测器**：它检测“渲染形状与名义参考不同”。显式 Arial 相对 YaHei 也会触发，若要判定“字体缺失”应再比对 SHA 或像素。
- **ROI 只覆盖底部**：脚本按底部字幕设计（Alignment 底部族）；顶部或中部字幕落在 ROI 之外。换对齐方式需扩展 ROI。
- **背景必须无亮物**：`peak-bg>25` 的 active 判据假设字幕像素明显亮于 ROI 背景；若背景有高亮物体，要先换回固定背景或加强 active 判定。
- **峰值分位数**：字形像素占比低，p99.5 这类分位数可能落到背景上，因此用 p99.95。低码率或小字号会影响 mask；先用 clean 确认 ink_luma=255、bbox 稳定。
- **有损编码**：crf12 编码会轻微改变边缘，bbox 宽高会抖动 1–2 像素；阈值给了余量。换编码器或硬编需要复测。
- **字体环境**：缺 Microsoft YaHei 时 clean 自身就会 fallback，参考基线错误。生成前用 `Test-Path C:\Windows\Fonts\msyh.ttc` 与 `arial.ttf` 检查。
- **`-itsoffset` 备选**：本实验改 ASS 时间窗 +0.4s，已实测 +400.0ms；`-itsoffset` 作为等价手段可用于对比验证。
- **Windows 中文路径**：在仓库根运行命令，Python 读写统一 `encoding="utf-8"`，打印前 `sys.stdout.reconfigure(encoding="utf-8")`。
- **零差异自检与字体前提**：`subs_true.json` 的 export 与 ref 同为 `clean.mp4`，是零差异自检，不能单独当独立阴性；独立阴性由 harness 自造样例与各 fake 例证明。clean 基准依赖本机存在 `msyh.ttc`/`arial.ttf`。

## 下一步

- 用真实编辑器 GUI（CapCut、Premiere、剪映等）导入 `bg.mp4` 和 SRT/ASS，导出各变体，再与 `clean.mp4` 真值及 `ref_arial.mp4` 比较。
- 扩展支持 `{\an}` 对齐覆盖、逐事件 Style、多行字幕、顶部/中部字幕、`BackColour`、`OutlineColour`、`\alpha`、淡入淡出。
- 字体取证：字形轮廓 IoU、字体选择日志、显式 Arial/YaHei 参考对比。
- 1080p/4K 导出：位置容差按分辨率归一化或按字号缩放；字体阈值本身是无量纲比值。

## 集成状态

- 已集成：`tools/plugins.py` 通过文件名自动发现 `tools/analyze_subs.py`，`tools/analyze.py subs` 与 `record.py --experiment subs` 均可直接调用；`analyze_subs(export, ass_spec=assets/subs/subs.ass, ref=assets/subs/clean.mp4)`。结果沿用 `results/demo/subs_*.json`，schema 不变。
- 调用约定：检测时间偏移时传名义 `subs.ass`；不要把变体 ASS 当作 `ass_spec`。`metrics.spec.ass` 当前固定为名义文件。
- 前置检查：`ffmpeg` 在 PATH、`msyh.ttc`/`arial.ttf` 存在、`assets/subs/*.mp4` 已生成；否则先跑 `python tools/gen_subs.py all`。
- 本次修订新增 `missing_cue` 信号与 `subs_fake_nosubs.json` / `subs_fake_partial.json` 两个负例，修复了「导出无字幕/缺 cue 时旧判据全 clear」的 P0 假阴性。
