# 03 · 色彩偏移（ΔE2000 对照）

**问题**：同一素材导出后，颜色是否整体偏移？是否发生了 range/matrix 误处理、色域缩水或 10bit→8bit 截断？

## 素材

`assets/color/source_bars.mp4` — 1920×1080, 30fps, 1s，4×4 共 16 色块（每块名义 RGB 见 `assets/color/bars_nominal.json`）：

```
white(235) gray50(128) black(16) light(200)
dark(40) red green blue
cyan magenta yellow skin(191,140,117)
orange purple teal pink
```

源编码：libx264 crf 8, yuv420p, bt709, limited range（写入了 `color_range=tv`, `colorspace=bt709`, `primaries=bt709`, `trc=bt709`）。

## 步骤

1. 把 `source_bars.mp4` 导入被测编辑器，导出同尺寸同 fps，编码器/参数固定。
2. 记录导出参数。
3. 运行：

```powershell
python tools/analyze.py color EXPORT.mp4 --ref assets/color/source_bars.mp4
```

## 指标

- 取中间帧，各色块中心 1/8 区域均值 RGB。
- 转 Lab（D65, sRGB gamma）；`dE2000_vs_nominal`（vs 名义 RGB）与 `dE2000_vs_ref`（vs 源导出解码）；`mean` / `max` / `worst_patch`。
- 同时输出 ffprobe 元数据：`color_range`, `color_space`, `color_transfer`, `color_primaries`, `pix_fmt`, bit depth。
- `signals.colour_shift_vs_ref_gt2 = mean_dE2000_vs_ref > 2.0`。

## 判定

| 读数 | 含义 |
|---|---|
| mean ΔE2000 ≤ 1–2 | 正常（编码噪声级别；源自身实测 mean 0.276） |
| mean ΔE2000 > 2 或单块 > 4 | 可疑色偏 |
| 全部色块整体 ±X | 常见：limited/full range 错配、bt601↔709 matrix 错、gamma 变化 |
| 只有饱和色偏、灰阶正常 | 常见：色度子采样/色域缩水/低码率 |
| 高光/暗部被夹 | 常见：色调映射、亮度范围截断 |

实测（ffmpeg 模拟 `eq=gamma=1.08:brightness=0.02`）：mean ΔE2000 vs ref 3.408、max 5.148 → 触发信号。

## 已知陷阱

- 色块边界有压缩渗漏与抗锯齿，采样只取中心 1/8。
- D65/sRGB 假设只覆盖 SDR；HDR 素材（PQ/HLG）与广色域需要另建标准（BT.2020 等）。
- 若软件改了色彩元数据（例如把 bt709 写成 bt601），实际像素可能"按错误矩阵解码后"才看起来偏色——需同时看元数据与像素。

## 下一步

- HDR 版本：PQ/HLG 10-bit、BT.2020，检查 tone mapping 与元数据。
- 灰阶 ramp 与 10-bit 量化台阶检测（banding）。
