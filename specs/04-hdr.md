# 04 · HDR 渲染真实性（PQ / BT.2020 / 10-bit / HDR10 元数据）

**问题**：软件导出 HDR 时，10-bit 精度、PQ 高光、BT.2020 色域与 HDR10 静态元数据是否真的保留？还是只改了扩展名/标签，像素已被降到 8-bit SDR、色域或矩阵错配、高光被截断？

## 素材

| 文件 | 用途 |
|---|---|
| `assets/hdr/source_hdr10.mkv` | 参考源：1280×720, 30fps, 60 帧（2 s，逐帧相同）。libx265 10-bit CRF 12，yuv420p10le；PQ / BT.2020 / BT.2020nc / tv，带 ST 2086 与 MaxCLL/MaxFALL |
| `assets/hdr/export_true_10bit_hdr10.mkv` | 正对照：同 10-bit HEVC、同 HDR10 标签、同元数据重编码（CRF 14） |
| `assets/hdr/export_fakeA_sdr8_bt709.mkv` | 负对照 A：HDR10→BT.709 直接转换（不做 tone-map，高光硬截断），libx265 8-bit CRF 16，yuv420p；标签 bt709，无 ST 2086/CLL |
| `assets/hdr/export_fakeB_meta_stripped.mkv` | 负对照 B1：像素保持 10-bit HDR10 标签，但去掉 ST 2086 和 MaxCLL/MaxFALL |
| `assets/hdr/export_fakeB_badmeta_tag.mkv` | 负对照 B2：像素仍是 10-bit PQ 数据，但标签改成 bt709，无 ST 2086/CLL |

测试图案（`python tools/gen_hdr.py` 自动生成，确定性，无随机 seed）：

- 中性背景 RGB (0.10, 0.10, 0.10)；
- 左上 16 档亮度阶梯，PQ 归一化码值 0.04 → 0.89；
- 右上高光区，PQ 归一化 0.995（约 10000 nits 级，源实测 luma 峰值 9678.3 nits）；
- 右下 6 个饱和 BT.2020 色块：红、绿、蓝、黄、青、品红，各通道取值 0.95/0.25 组合。

颜色标签和静态元数据只通过 `libx265` 的 `-x265-params` 写入：

```
colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc
master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)
max-cll=1000,400
```

`ffprobe` 读出的本机实测元数据：`mastering_display.max_luminance=10000000/10000`（1000 nits），`min_luminance=1/10000`（0.0001 nits），`content_light={max_content: 1000, max_average: 400}`。

> 已知限制：本机 ffmpeg/x265 会把更高的主显示亮度/CLL 夹到 1000（实测传入 `L(100000000,1)` 和 `max-cll=10000,400` 后，ffprobe 仍报 1000 nits / 1000）。高光像素接近 10000 nits 而元数据上限只有 1000 nits，这是编码器限制而不是像素损坏；分析器不从元数据反推像素亮度。

## 步骤

1. 生成素材（如需跳过结果 JSON 用 `--assets-only`）：

```powershell
python tools/gen_hdr.py
```

2. 把 `source_hdr10.mkv` 导入被测编辑器，项目设为 HDR10 / PQ / Rec.2020，固定分辨率、帧率、编码器后导出（模拟导出见上表）。
3. 记录导出参数并保存文件；核对 `ffprobe` 的 pix_fmt、transfer、primaries、matrix、range 和 side data。
4. 运行分析器（输出纯 JSON）：

```powershell
python tools/analyze_hdr.py EXPORT.mkv --ref assets/hdr/source_hdr10.mkv
```

模块接口：`analyze_hdr(path, ref=None) -> dict`，返回含 `signals`（bool 字典）与 `probe` 的字典。不给 `--ref` 时按名义 HDR10 布局比较（bit depth 10、4:2:0、tv、bt2020nc、smpte2084、bt2020、假定有 ST 2086/CLL），ΔE 不可用。

## 指标

- `probe`：从 `pix_fmt`/`bits_per_raw_sample` 推断 `bit_depth` 与 `chroma_subsampling`；读取 `color_transfer`、`color_primaries`、`color_space`、`color_range`；收集 ffprobe 的 stream side_data 和首帧 SEI side_data 得到 `mastering_display`（ST 2086）与 `content_light`（MaxCLL / MaxFALL）。缺失为 `null`。
- `decode`：按文件原生位深解码中间帧，再按容器声明的 range 线性换算到 10-bit 等价值（limited: Y 64–940, C 64–960；full: 0–1023），不使用 ffmpeg 的位深上采样。归一化：limited tv `Y=(code-64)/876`、`C=(code-512)/896`；full `Y=code/1023`、`C=(code-512)/1023`。
- `luma`：`normalized_mean/std/min/max`；`clip_ratio_ge_0.95 = P(normalized luma ≥ 0.95)`；`peak_nits_tagged` / `mean_nits_tagged` 用文件声明的 transfer 做 EOTF（PQ / BT.709 / HLG）换算成 nits；另输出始终按 PQ EOTF 计算的 `peak_nits_pq` / `mean_nits_pq` 供诊断。
- `highlight`：高光 ROI 的 `mean_norm`、`clip_ratio_ge_0.95`、`peak_nits_tagged`、`mean_nits_tagged`。
- `staircase`：16 档亮度条各自的 `mean_norm` 与 `mean_nits_tagged`。
- `colour_patches`：6 个色块中心区域按文件声明的 matrix/primaries/transfer 解码到 HDR-Lab（D65，白点 Y=10000 nits）并给出 ΔE2000 对照。
- `vs_ref`（有参考时）：`highlight_delta_e2000` 均值与 p95、`colour_patches_delta_e2000` 均值及逐块 ΔE；`highlight_mean_retention = out HL mean_norm / ref HL mean_norm`；`peak_nits_retention = out luma.peak_nits_tagged / ref luma.peak_nits_tagged`；`clip_ratio_increased = out clip_ratio − ref clip_ratio`；`luma_code_diff_norm`、`chroma_code_diff_norm`。

阈值（`tools/analyze_hdr.py` 的 `THRESHOLDS`，写入 JSON 的 `thresholds`）：

```python
highlight_peak_retention_min = 0.85
highlight_mean_retention_min = 0.90
clip_ratio_delta_max          = 0.05
highlight_delta_e_max         = 5.0
colour_delta_e_max            = 2.0
```

`signals` 定义：

- `bit_depth_degraded`：输出 bit_depth < 参考（或名义 10）。
- `chroma_subsampling_degraded`：色度采样档位低于参考（或名义 4:2:0）。
- `transfer_changed` / `primaries_changed` / `matrix_changed` / `range_changed`：对应标签与参考（或名义值）不同。
- `mastering_display_lost` / `content_light_lost`：参考有而输出缺；`_changed` 仅在同时有参考、两边都有且值不同时触发。
- `highlight_peak_collapsed_vs_ref`：`peak_nits_retention < 0.85`。
- `highlight_mean_collapsed_vs_ref`：`highlight_mean_retention < 0.90`。
- `highlight_clip_ratio_increased_vs_ref`：`clip_ratio_increased > 0.05`。
- `highlight_delta_e_gt5_vs_ref`：高光区平均 ΔE2000 > 5.0（需要参考）。
- `colour_delta_e_gt2_vs_ref`：色块平均 ΔE2000 > 2.0（需要参考）。

所有判据都相对 `--ref`（或名义 HDR10 基线），不使用绝对码值拍脑袋。

## 判定

| 读数 / 信号 | 含义 |
|---|---|
| 全部 `signals` 为 false，`peak_nits_retention≈1`、ΔE≈0 | 10-bit HDR10 像素与标签/元数据都保住了 → true |
| `bit_depth_degraded` + `transfer/primaries/matrix_changed` + 元数据 lost | 导回 8-bit SDR（HDR→SDR 转换/截断） |
| `peak_nits_retention < 0.85` 或 `highlight_mean_collapsed` | 高光被色调映射/压暗，峰值亮度塌缩 |
| `clip_ratio_increased > 0.05` | 高光被夹，高亮像素比例显著高于参考（假 HDR 的典型症状） |
| 高光 ΔE > 5 或色块平均 ΔE > 2 | 像素级颜色/亮度已经不等于参考，不只是标签问题 |
| 像素位深/标签/元数据都正常，但只有元数据 lost | 像素仍是 HDR10，HDR10 容器元数据不完整（fake-B1） |
| 10-bit 像素但 transfer/primaries 改成 bt709 | 播放器会按 SDR EOTF 显示（峰值从 ~9573 nits 掉到 ~99 nits），像素 ΔE 巨大（fake-B2） |

结论口径：任一位深、标签、峰值、clip、ΔE 信号为 true 就不能叫"真 HDR10 导出"；只有元数据 lost 时，说明像素可能还是 HDR10，但 HDR10 静态元数据缺失，需在报告里单独列出。

## 实测

`python tools/gen_hdr.py` 后实测（参考 `source_hdr10.mkv`；信号数 = `signals` 中为 true 的条数）：

| 导出 | pix_fmt / bit | transfer / primaries / matrix / range | ST2086 / CLL | luma 峰值 nits（按声明 EOTF） | peak_ret | HL mean_ret | clip_ratio（Δ vs ref） | 高光 ΔE | 色块 ΔE | 信号数 |
|---|---|---|---|---|---|---|---|---|---|---|
| source（参考自身） | yuv420p10le / 10 | smpte2084 / bt2020 / bt2020nc / tv | 有 / 1000,400 | 9678.3 | 1.0 | 1.0 | 0.13805 (0) | 0.0 | 0.0 | 0 |
| true（真 HDR10 重编码） | yuv420p10le / 10 | smpte2084 / bt2020 / bt2020nc / tv | 有 / 1000,400 | 9573.48 | 0.9892 | 1.0 | 0.13805 (0) | 0.0 | 0.0 | 0 |
| fake-A（8-bit 直转截断） | yuv420p / 8 | bt709 / bt709 / bt709 / tv | 无 / null | 100.0 | 0.0103 | 1.0046 | 0.44298 (+0.30493) | 86.335 | 53.519 | 10 |
| fake-B1（10-bit 去元数据） | yuv420p10le / 10 | smpte2084 / bt2020 / bt2020nc / tv | 无 / null | 9573.48 | 0.9892 | 1.0 | 0.13805 (0) | 0.0 | 0.0 | 2 |
| fake-B2（10-bit 错标签） | yuv420p10le / 10 | bt709 / bt709 / bt709 / tv | 无 / null | 99.08 | 0.0102 | 1.0 | 0.13805 (0) | 86.458 | 53.836 | 8 |

触发信号：

- true：**无**（0 条）。
- fake-A：`bit_depth_degraded`, `transfer_changed`, `primaries_changed`, `matrix_changed`, `mastering_display_lost`, `content_light_lost`, `highlight_peak_collapsed_vs_ref`, `highlight_clip_ratio_increased_vs_ref`, `highlight_delta_e_gt5_vs_ref`, `colour_delta_e_gt2_vs_ref`（10 条全触发）。luma `normalized_max=1.00913`，高光区 mean_norm=1.0（SDR 上已顶满）。
- fake-B1：只触发 `mastering_display_lost`, `content_light_lost`（2 条）；像素读数与 true 相同（ΔE 0、peak_ret 0.9892、clip 不变）。
- fake-B2：`transfer_changed`, `primaries_changed`, `matrix_changed`, `mastering_display_lost`, `content_light_lost`, `highlight_peak_collapsed_vs_ref`, `highlight_delta_e_gt5_vs_ref`, `colour_delta_e_gt2_vs_ref`（8 条）；峰值被按 bt709 EOTF 判成 99.08 nits，像素码值其实没变（`luma_code_diff_norm=3e-05`）。

正负例读数差异明确：true 的 `peak_ret=0.9892` 与 ΔE=0，fake-A 的 `peak_ret=0.0103`、ΔE>86、clip 比例从 0.138 跳到 0.443。结论 JSON 已写入 `results/demo/hdr_true.json`（true）与 `results/demo/hdr_fake.json`（fake-A）。

## 已知陷阱

- 本机 ffmpeg 8.1.1 只用输出色彩参数 `-color_trc` / `-color_primaries`（rawvideo→MKV）时，ffprobe 读到 transfer/primaries 为 `unknown`；用 lavfi 输入且同时给 flags 与 x265-params 的测试里也出现过 `unknown`。只有 x265-params 单独写入的路径稳定得到 smpte2084/bt2020，因此生成脚本只用 x265-params 写标签，不加输出色彩参数。
- HDR 静态元数据在 HEVC 中常以 SEI 形式出现在帧 side_data 里，stream side_data 可能为空；必须同时读 `ffprobe -show_frames` 的 side_data，否则会把正常的 true 误判为元数据丢失。
- ffmpeg 从有 side data 的视频文件再编码时会自动带出输入元数据；测试"去掉元数据"要从 rawvideo（无 SD）起编，否则 ffmpeg 会替你补回来。
- rawvideo 解码陷阱：直接给 8-bit 源加 `-pix_fmt yuv420p10le` 会让 ffmpeg 做位深/范围转换，掩盖 8-bit 截断；本分析器按原生位深取帧再数值换算。
- 转换链范围陷阱：本机 zscale 直转 BT.709 输出实际是全范围像素（最大 255），若不打 `scale=in_range=full:out_range=tv`，会得到"像素 255 但标签 tv"的假象，clip 比例被虚高；生成脚本已加该范围压缩。
- 10000-nit 高光 vs 1000-nit 元数据：本机 x265 对主显示亮度/CLL 有 1000 nits 上限，源测试图案峰值 ~9950 nits，因此元数据的 max_luminance 不能当像素峰值用；分析器只把元数据当"元数据是否丢失/变化"的依据。
- 所有帧相同，P 帧可能把静态图案完好保留，读数比真实运动素材乐观；编码器间 CRF 差异也会影响 ΔE（true 的峰值 9573 vs 源 9678 是 CRF 13→14 的正常编码损失）。
- 4:2:0 色度下采样和压缩渗漏会影响色块中心读数，因此只用色块中心区；HDR-Lab 是带 D65/10000-nit 白点的近似色度空间，不等同于显示设备的真实色调映射。
- `clip_ratio_delta_max=0.05` 能抓住硬截断，但温和的 tone-map（如 Hable）可能只增加 ~0.016 的 clip 比例而不触发这一条；此时 peak/ΔE/transfer 信号仍会触发，报告里应联合判断。
- `peak_nits_tagged` 依赖文件自己的 transfer 标签：把 PQ 像素错标成 bt709 时，峰值会被显示成 ~99 nits（fake-B2）。这不代表像素真的变暗，而是"播放器按错 EOTF 解释"的后果，ΔE 才是像素变化。

## 下一步

- 加运动版和渐变版素材：测逐帧高光稳定、10-bit 量化台阶/banding、色调映射的时间连续性。
- 增加 HLG、12-bit、4:2:2/4:4:4 和 Dolby Vision 动态元数据（RPU）检查。
- 用真实 NLE（Resolve/Premiere/CapCut 等）导出替换 ffmpeg 模拟，验证"标签正确但像素不真"的常见路径。
- 增加"元数据自洽性"信号：把 ST 2086 max_luminance、MaxCLL 与测得像素峰值对比，并输出差异；当前只检查元数据存在/变化。
- 校准 `clip_ratio_delta_max` 与 tone-map 变体（用多组真实 tone-map 曲线扫描），找出不误报 true 且能抓住温和映射的区间。
- 给 `rtcommon`/`record.py` 增加 HDR 公共字段（side_data 摘要、pix_fmt→bit_depth 映射），减少 `analyze_hdr.py` 里的重复实现。
