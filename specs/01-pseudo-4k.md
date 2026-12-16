# 01 · 伪 4K 检测（有效高频细节）

**问题**：导出参数写 3840×2160 时，像素里是否真的带了超过 1080p 网格奈奎斯特频率的细节？还是渲染管线实际在 1080p/更低分辨率完成，再放大到 4K？

## 素材

| 文件 | 用途 |
|---|---|
| `assets/pseudo4k/source_4k.mp4` | 3840×2160, 30fps, 1s。逐像素白噪声（luma 频谱在各径向频段基本平坦），seed 20261216 |
| `assets/pseudo4k/source_1080.mp4` | 1920×1080 同构（seed 20261217），用于记录"源只有 1080p 时软件的放大策略" |
| `assets/pseudo4k/upscale_reference.mp4` | 正对照：`source_4k → 1080p(area) → bicubic 4K`，代表"管线在 1080p 完成再放大"的伪 4K |

素材编码：libx264 crf 8, yuv420p, bt709, limited range。编码后 `hi` 频段仍显著（H.264 crf 8 的 luma 响应平缓），这是能测的前提。

> 备注：最初用 zone-plate chirp 做激励；实测其径向功率随频率下降，`0.30–0.45` 频段本来就几乎为空，无法区分真假 4K。白噪声频谱平坦，故改用白噪声。

## 步骤

1. 把 `source_4k.mp4` 导入被测编辑器，项目分辨率设 4K，**固定其余导出参数**（帧率 30、码率/CRF、编码器），导出 4K。
2. 可选：把 `source_1080.mp4` 也按 4K 导出，记录"源只有 1080p 时软件的放大策略"（本身不算缺陷，是基线）。
3. 记录导出参数并保存文件。
4. 运行：

```powershell
python tools/analyze.py pseudo4k EXPORT.mp4 --ref assets/pseudo4k/source_4k.mp4
```

## 指标

- 取帧中心 `n×n` luma（n = 2048@4K / 1024@1080p），乘 2D Hann 窗，`fft2` 得功率，径向分箱 64 档（0–0.5 cycles/px）。
- 频段平均功率：`low = 0.02–0.08`、`mid = 0.10–0.20`、`hi = 0.30–0.45`（hi 全部位于 1080p 奈奎斯特 0.25 之上）。
- `hi_vs_low_db = 10·log10(hi/low)`。
- 相对参考：`hi_retention_vs_ref_db = 10·log10(hi_out/hi_ref)`；`hi_deficit_vs_ref_db = hi_retention − ref_hi_vs_low_db`。
- `signals.hf_above_1080p_nyquist_collapsed = hi_deficit_vs_ref_db < −10 dB`。

## 判定

| 结果 | 含义 |
|---|---|
| deficit 接近 0 dB（如 ±3） | 管线保住了 4K 高频 → 真 4K |
| deficit < −10 dB | 4K 频段能量塌陷 → 实际信息来源 ≤1080p，疑似放大 / 低分辨率管线 |
| `upscale_reference.mp4` 的读数 | 伪 4K 基准线，用于校准阈值（实测约 −15 dB） |

## 已知陷阱

- 编码本身会砍高频；所以始终相对"同一素材、同一编码器"的参考。
- 4:2:0 只保留 1/2 色度分辨率；本实验只测 luma。
- 源不是原生 4K 或源被过度压缩时，参考基线本身就没有 `hi` 能量。
- 若导出是 HDR/10-bit，先确认解码路径（当前分析器按 8-bit luma 处理）。
- 静止噪声帧让 P 帧容易保住细节，读数偏乐观；后续需加逐帧变化版本。

## 下一步

- 加带运动版本（逐帧不同噪声），避免 P 帧把细节保住。
- 加"锐化/降噪"检测：对比 4K 频段能量与 1080p→4K 上采样的相位相关性。
