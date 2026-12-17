# 06 · 多次编辑导出（代际重编码损失）

**问题**：同一项目反复「导入 → 导出」N 次（每一代都重新编码），画质每次掉多少？是第 1 代就掉完，还是逐代累积？码率、SSIM 是否跟着掉？画面是否出现色带/块状？

## 素材

`assets/multigen/source.mp4` — 1280×720, 30fps, 2s（60 帧），由 `tools/exp_multigen.py` 确定性生成（seed 20261216），libx264 crf 8、gop 60、yuv420p、bt709、limited range（即第 0 代 / 基线）：

- 画面内容：二维渐变底 + 每帧重新生成的 sigma=8 高斯噪声 + 一个每帧位移的 80px 白色方块 + 底部 8 条彩条（约 y=580..700）+ 一段**无噪声的纵向灰度 ramp**（x 1040..1260, y 160..560，约 173 个亮度级），用于色带代理指标。
- 实测：源 18,145,275 bytes ≈ 72,581 kbps（crf 8 对噪声几乎无损上限）；`sha256 = 9c80bf6bf961b7e056edb225377626a576319d835e852165bbefb968a8396ae0`。
- 源文件在后续运行中复用（不重新生成）；需要复现基线时加 `--force-source`。

## 步骤

1. 生成/复用源：运行脚本时自动检查，没有 `assets/multigen/source.mp4` 就生成（已存在则复用；`--force-source` 强制重生成）。
2. 链路：第 k 代 = 把第 k−1 代的成品用 `libx264 -preset medium -crf 20 -g 60 -pix_fmt yuv420p` 重新编码；第 0 代 = source。`-map_metadata -1 -an`，并重新写入 bt709 色彩标记。
3. 每代用 ffmpeg 滤镜对它和 **source** 比对：`psnr`、`ssim`、`libvmaf`（模型 vmaf_v0.6.1，本环境可用），另保留对该代**上一代**（vs_prev）的比对；同时记录 ffprobe 元数据、文件大小、码率。
4. 运行：

```powershell
# 正例（链路，10 代，crf 20）
python tools/exp_multigen.py --generations 10 --crf 20 --tag chain --out results/demo/multigen_chain.json

# 负例（clean 干净导出，1 代，crf 15）
python tools/exp_multigen.py --generations 1 --crf 15 --tag clean --out results/demo/multigen_clean.json
```

`--generations N` 默认 10，`--crf` 默认 20，`--preset` 默认 medium，`--gop` 默认 60，`--tag` 决定中间文件目录 `assets/multigen/<tag>/gen_XXX.mp4` 与默认 JSON 名；`--no-vmaf` 可跳过 VMAF；`--out` 指定记录路径。

## 指标

- `psnr_y`、`psnr_avg`（对 source），`psnr_min_y` / `psnr_min_y_frame`（逐帧最差）、`ssim_y`、`ssim_all`、`ssim_min_all`、`vmaf_mean` / `vmaf_min`（对 source）；
- 每代 `vs_prev.{psnr_y,ssim_all,vmaf_mean}`（相对上一代的单代损失）；
- `bitrate_kbps`、`size_bytes`；`probe`（ffprobe 元数据）；
- `banding`：无噪声 ramp ROI 中灰阶平台长度代理（`ramp_p95_run_px`、`ramp_mean_run_px`、`ramp_unique_levels`、`ramp_runs`）；
- 汇总 `metrics.summary`：`psnr_y_drop_gen1_to_genN`、`vmaf_drop_gen1_to_genN`、`ssim_all_drop_gen1_to_genN`、`bitrate_ratio_last_first`、`banding_p95_ratio_last_vs_source` 等；
- 全部数组在 `metrics.generations[]`，每条 = 一代；信号在 `metrics.signals`。

信号定义（阈值全部相对 source 基线；`generation loss` 类阈值比较 **第 1 代 vs 第 N 代**，即反复重编码造成的累积漂移）：

| 信号 | 公式 | 阈值 |
|---|---|---|
| `generation_loss_gt_0.5db` | `psnr_y(gen1) − psnr_y(genN)` | > 0.5 dB |
| `vmaf_drop_gt_2` | `vmaf_mean(gen1) − vmaf_mean(genN)` | > 2.0 分 |
| `bitrate_inflation` | `bitrate_kbps(genN) / bitrate_kbps(gen1)` | > 1.20 |
| `banding_risk`（可选，粗代理） | `ramp_p95_run_px(genN) / ramp_p95_run_px(source)` | > 1.4 |

`N = 1` 时前三项无法计算，脚本输出 `false`（JSON 里 drop 字段为 `null`）；`vmaf` 不可用时 `vmaf_drop_gt_2 = null` 并写入 `config.vmaf_error`。

## 判定

### 实测读数（ffmpeg 8.1.1，同一台机器）

**source**：PSNR-Y 参考自身；VMAF 参考自身；ramp p95 = 4.0 px，ramp 亮度级 173。

**clean（1 代，crf 15）**：`gen_001.mp4` 2s / 11,495,201 bytes / 45,980.804 kbps：

| gen | PSNR-Y | SSIM(all) | VMAF mean | kbps | size (B) | vs_prev PSNR-Y | ramp p95 |
|---|---|---|---|---|---|---|---|
| 1 | 43.6534 | 0.987967 | 97.6770 | 45980.8 | 11495201 | — | 4.0 |

信号：`generation_loss_gt_0.5db=false`（1 代无数值）、`vmaf_drop_gt_2=false`、`bitrate_inflation=false`、`banding_risk=false`（4.0/4.0=1.0）。**不触发重损信号**。

**chain（10 代，crf 20）**：

| gen | PSNR-Y | SSIM(all) | VMAF mean | kbps | size (B) | vs_prev PSNR-Y | vs_prev VMAF | ramp p95 |
|---|---|---|---|---|---|---|---|---|
| 1 | 38.7257 | 0.962136 | 95.7484 | 28747.3 | 7186820 | — | — | 5.0 |
| 2 | 38.3729 | 0.959172 | 95.5423 | 28530.9 | 7132714 | 48.0895 | 98.8256 | 5.5 |
| 3 | 38.2441 | 0.958148 | 95.3369 | 28438.7 | 7109679 | 50.9033 | 99.2977 | 5.6 |
| 4 | 38.1628 | 0.957558 | 95.4820 | 28367.7 | 7091918 | 51.9702 | 99.8270 | 6.0 |
| 5 | 38.0976 | 0.957109 | 95.4002 | 28317.5 | 7079387 | 52.8483 | 99.6980 | 5.55 |
| 6 | 38.0302 | 0.956605 | 95.3455 | 28272.6 | 7068142 | 53.2065 | 99.8330 | 5.55 |
| 7 | 37.9739 | 0.956249 | 95.3472 | 28239.5 | 7059864 | 53.6706 | 99.7854 | 6.0 |
| 8 | 37.9254 | 0.955889 | 95.2285 | 28215.4 | 7053839 | 54.1480 | 99.8144 | 6.0 |
| 9 | 37.8761 | 0.955549 | 95.1944 | 28191.2 | 7047789 | 54.0740 | 99.7520 | 5.6 |
| 10 | 37.8261 | 0.955231 | 94.9137 | 28150.3 | 7037574 | 53.6817 | 99.7078 | 6.0 |

**第 1 代 vs 第 10 代漂移**：PSNR-Y **−0.8996 dB**（每步 ≈ −0.100 dB），SSIM(all) −0.006905，VMAF mean −0.8347，码率 −2.08%（无膨胀），ramp p95 5→6（相对 source 4→6 = 1.5×）。

信号：`generation_loss_gt_0.5db=true`、`vmaf_drop_gt_2=false`、`bitrate_inflation=false`、`banding_risk=true`。

### 判读表

| 读数 | 含义 |
|---|---|
| gen1 PSNR-Y 只有 38.7 dB，而 gen1→gen10 只再掉 0.9 dB | 相对读数：相对 source，首代差距大、后续累积漂移小；不能把 source 自身 crf8 的编码损失计入「首代损失」 |
| gen1→genN PSNR-Y 累计 > 0.5 dB，每步 0.1–0.2 dB | 逐代累积损失成立 → `generation_loss_gt_0.5db` |
| gen2..genN 的 vs_prev PSNR-Y 很高（48–54 dB）但 VMAF/SSIM 仍持续微降 | 每一代相对上一代变化很小，但相对 source 的误差在缓慢叠加；不要只看 vs_prev |
| VMAF 在 95+ 平台小幅波动（<1 分） | x264 crf20 下 VMAF 不敏感；VMAF 掉 2 分以上要更高压缩/更多代 |
| 码率大致不变或略降 | 反复重编码不会必然码率膨胀；膨胀出现在第一代把噪声抹平后的「再量化」阶段（见隔离试验 crf30） |
| 色带代理 p95 变长 | 仅粗提示：无噪声 ramp 的亮度级从 173 掉到 169，平台长度 P95 4→6 px；低置信度 |

### 复现阈值翻转

| 用例 | PSNR 累计(dB) | VMAF 累计(分) | 码率比 genN/gen1 | 触发信号 |
|---|---|---|---|---|
| clean（1 代 crf15） | n/a | n/a | 1.0 | 无 |
| chain（10 代 crf20） | 0.8996 | 0.8347 | 0.9792 | `generation_loss_gt_0.5db=true`, `banding_risk=true` |
| 隔离性检查：chain crf30（`assets/multigen/chain_crf30.json`） | 0.0724 | 2.8076 | 2.0890 | `vmaf_drop_gt_2=true`, `bitrate_inflation=true`（此时 PSNR 信号反而不触发） |

crf30 这一组说明：同一套信号在更低质量档位上 VMAF/码率会翻转；`generation_loss_gt_0.5db` 不触发是因为相对 source 的 PSNR 已被第一代量化误差主导（32.26 → 32.19），是阈值/基线原因，不是「无损失」。

## 已知陷阱

- **PSNR 基线偏高会使阈值不敏感**：gen1 已经把相对 source 的 PSNR 拉到 38.7 dB，后面每代只掉 ~0.1 dB；本文只测了单一 source（crf8），未做 source CRF 扫描，可能与源编码 baseline 高度有关。判据应比较「gen1 vs genN」，而不是「source vs genN」，否则把首次导出损失混进了多代损失。
- **VMAF 未达阈值**：crf20 时 VMAF 在 94.9–95.7 之间，10 代只掉 0.83 分，`vmaf_drop_gt_2` 不触发；不要因为 VMAF 没动就认为没有退化（PSNR/SSIM 都在掉）。
- **SSIM 饱和**：0.955–0.962 区间，10 代掉 0.0069；平面渐变+噪声源对 SSIM 不敏感。
- **码率不等同画质**：crf20 下码率逐代略降（28.75→28.15 Mbps，-2%），因为先被平滑的噪声让后一代更好压。若只盯「码率膨胀」会漏掉退化。
- **色带代理的低置信度**：ramp ROI 虽无噪声，但经 crf20 的 8-bit 量化后，平台长度只用 p95 单值跳变（4→5.5→6）区分；0.1 级的差异靠整数像素不可靠。只当提示，不作为硬门限；后续应换更平的 ramp 图案（更多像素/级）。
- ffmpeg 的 `psnr` 与 `ssim` 不能在同一 `-lavfi` 里共用同一对 `[0:v][1:v]` 标签（第二个滤镜报 option not found），脚本分两次跑。
- 重新编码命令里 `-map_metadata -1` 以免第 k 代继承上一代的编码器元数据；ffprobe 读 `color_transfer` / `color_primaries` 为 null（mp4 未写入 transfer/primaries 标签），但像素空间是 bt709/tv，且各代一致，不影响相对测量。
- 文件在 `assets/multigen/<tag>/gen_XXX.mp4`，每次运行会清掉同 tag 旧文件；`vmaf` 用 `shortest=1` 以对齐 60 帧；Python 里 `bytes`/`json` 编码设为 utf-8，中文路径 OK。

## 下一步

- 4K / HDR（10-bit, PQ/HLG）版本；并对 720p 源用 `vmaf_v0.6.1` 之外的分辨率模型复核 VMAF 饱和。
- 增加 crf 序列（18 / 20 / 23 / 28 / 30）扫描，画出「每代损失 vs crf」曲线，动态标定阈值。
- 真实编辑器（而非 ffmpeg 模拟）的导出链；含音频的工程；不同 GOP/预设；两遍编码。
- 专用 banding 素材：平滑 10-bit ramp 多帧，量化台阶检测（非只靠平台长度）。
