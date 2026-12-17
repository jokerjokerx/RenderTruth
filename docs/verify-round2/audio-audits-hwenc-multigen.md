# 第二轮交叉审计：硬件编码（07）+ 多次导出（06）

- 审计对象：`RenderTruth` @ `c517bdf`（工作树原有改动为零；本报告为新增未跟踪文件）。
- 审计日期：2026-12-16。环境：本机 ffmpeg/ffprobe 8.1.1、Python 3.14.3（numpy 2.5.0）。
- **审计结论：PASS（数值与记录可复算）**。未发现 P0/P1 级数值错误或信号极性错误；发现若干文档口径、证据可追踪性及验证覆盖问题（P2/P3，见 §5）。`verify_all.py` 在临时副本中实测 **71 PASS / 0 FAIL / 1 SKIP，exit 0**。

## 1. 复算命令

```powershell
cd <repo-root>
git rev-parse --short HEAD           # c517bdf
git status --short                   # 仅 docs/verify-round2/ 未跟踪

# 项目自带对比入口（只读记录，输出写 %TEMP%）
python tools/exp_hwenc.py --compare results/demo `
  --out "$env:TEMP\rt_round2_work\hwenc_compare_audit.json"

# 独立复算：全部 hwenc 文件 + multigen clean/chain/crf30 各代
python "$env:TEMP\rt_round2_audit.py"
# 输出：%TEMP%\rt_round2_work\audit_hwenc.json, audit_multigen.json
```

独立复算使用 ffmpeg 滤镜图（PSNR/SSIM/VMAF 共用同一对输入，VMAF 的畸变输入放在第一位），不调用项目 analyzer：

```powershell
ffmpeg -hide_banner -i EXPORT -i REF -lavfi `
  "[0:v]split=3[a][b][c];[1:v]split=3[d][e][f];[a][d]psnr;[b][e]ssim;[c][f]libvmaf=shortest=1" -f null -
ffprobe -v error -select_streams v:0 `
  -show_entries stream=codec_name,profile,bit_rate:stream_tags=encoder -of json EXPORT
```

临时副本的端到端验证：

```powershell
$tmp = Join-Path $env:TEMP 'rt_verify_clone_audio'
Copy-Item -Path '<repo-root>' -Destination $tmp -Recurse -Force
Set-Location $tmp
python tools\verify_all.py
# verify_all: 71 PASS, 0 FAIL, 1 SKIP -> PASS；CLONE_EXIT=0
```

注：该副本复制了工作树（含 gitignored `assets/`），不是从 git 全新 clone。

## 2. hwenc 复算结果

四份记录的文件 sha256、size、probe、实际流码率与编码器 tag 均一致；`ffprobe` 识别编码器分别为 `libx264`、`h264_nvenc`、`libx265`、`hevc_nvenc`。

| 记录 | 实际 kbps | VMAF 独立复算 | VMAF 记录 | PSNR avg | SSIM all |
|---|---:|---:|---:|---:|---:|
| `hwenc_sw_h264.json` | 3803.511 | 97.1855 | 97.1855 | 34.8523 | 0.820091 |
| `hwenc_nvenc_h264.json` | 6175.731 | 99.0171 | 99.0171 | 35.3518 | 0.825816 |
| `hwenc_sw_h265.json` | 5807.022 | 98.5450 | 98.5450 | 35.3904 | 0.827890 |
| `hwenc_nvenc_h265.json` | 6838.158 | 98.9959 | 98.9959 | 35.5835 | 0.832860 |

所有复算值在四位小数（VMAF/PSNR 四位小数，SSIM 六位）与记录一致。对比口径复算也一致：

| 编码族 | ΔVMAF | ΔPSNR avg | ΔSSIM | 大小差 | 耗时比 | 实际码率差 |
|---|---:|---:|---:|---:|---:|---:|
| H.264 NVENC − libx264 | +1.8316 | +0.4996 dB | +0.0057 | +62.282% | 2.060x | +2.372 Mbps |
| HEVC NVENC − libx265 | +0.4509 | +0.1931 dB | +0.0050 | +17.593% | 5.869x | +1.031 Mbps |

- 耗时（1.1739/2.4183/6.9581/1.1856 s）是记录内的 3 次中位数；本次没有重新计时（硬件编码耗时受 GPU 频率/调度影响，重测不是确定性复核）。README 的 3.804/6.176 Mbps、VMAF 97.19/99.02、PSNR 34.85/35.35 与四份记录一致。
- **“NVENC 效率”措辞没有越界**：spec 07 的两处说明（L73–75）及 README L115 都明确实际码率不等，不能把质量差归因于压缩效率。这是正确限定，应保留。
- **VMAF 近上限需谨慎**：H.264 NVENC 的 VMAF 99.02 已接近分数上限，接近上限可能压缩指标差距；PSNR/SSIM 同向，尚不改变“本组实测更高”的事实。`spec 07` 当前只声明模型依赖，建议不必把 VMAF 单独当效率证据。
- **小问题（P3）**：`specs/07-hwenc.md:74` 的 “x264/x265 单遍 ABR 在短片里欠码率” 对 x265 过宽：x265 实际 5.807/6 Mbps = 96.8%，接近目标；x264 的 63.4% 才明显欠码。建议改为“x264 明显低于目标；x265 接近目标但仍有差距”。
- **README 标签（P3）**：`README.md:31` 只写 “nvenc”，实际引用的是 `h264_nvenc`（非 HEVC）；spec 表已列全，但 README 可写成 “nvenc-H.264” 避免歧义。

## 3. multigen 复算结果

对 clean（N=1）、chain crf20（N=10）、crf30（N=10）每一代重新比对 source 与上一代，PSNR/SSIM/VMAF、bitrate、size、sha256 均与记录一致（按项目四位小数舍入规则；仅一处 PSNR 原始六位差 0.0001 来自四舍五入，不影响汇总）。

| 用例 | PSNR-Y 累计 | VMAF 累计 | 码率比 N/1 | banding p95 比 | 触发的信号 |
|---|---:|---:|---:|---:|---|
| clean, crf15, N=1 | — | — | 1.0 | 1.0 | 无 |
| chain, crf20, N=10 | 0.8996 dB | 0.8347 | 0.9792 | 1.5 | `generation_loss_gt_0.5db`, `banding_risk` |
| chain_crf30, N=10 | 0.0724 dB | 2.8076 | 2.0890 | 1.25 | `vmaf_drop_gt_2`, `bitrate_inflation` |

- `README.md:30` 的 “−0.90 dB / VMAF −0.83；crf30 VMAF −2.81，码率 ×2.09” 与记录一致。
- N=1 的 `bitrate_ratio_last_first=1.0` **不是缺陷**：spec L48 只要求三个 drop/signal 字段为 `null/false`，比值 1.0 合法；先前疑点已排除。
- `crf30` 的 g1→g2 码率从 124.564 kbps 跳到 251.372 kbps，随后约 260–274 kbps；数据只能确定翻转发生代际，不能证明机制。

## 4. verify_all 覆盖核查

- 临时副本实测结果与 README L38 一致：**71 PASS / 0 FAIL / 1 SKIP**（SKIP 为 `regression_demo.json` 非 record 报告产物）。
- 输出中 hwenc 四份与 multigen 两份**只有 `schema` 行**；没有 `demo-consistency` 或 `demo-recompute` 行。代码路径见 `tools/verify_all.py:706-728`：`classify_demo_name()` 对这两类名字不返回 kind，registry 没有 `experiment='hwenc'`/`'multigen'` 的 analyzer 时 recompute 直接 SKIP。因此 README L43 的 “analyzer 重算一致” 对这两项实验并不适用，属验证覆盖口径问题（P2）。
- 建议：为 `hwenc`/`multigen` 增加最小校验/重算适配（例如调用 `exp_hwenc.py --compare` 并校验输出结构），或明确在 README 写出“无 analyzer 时为 schema-only”；本轮未修改共享文件。

## 5. 问题分级与建议修改（不阻断 PASS）

| ID | 级别 | 位置 | 问题 | 建议 |
|---|---|---|---|---|
| Q1 | P2 | README L43 | 泛称 verify_all 做 analyzer 重算一致，hwenc/multigen 实测仅 schema | 补适配，或明确标注 schema-only |
| Q2 | P2 | README L116；spec 06 L107、L117 | 用 “VMAF/码率信号是饱和” 描述阈值未触发：crf20 VMAF 94.9–95.7、差值 0.83<2 只能说明未达阈值/灵敏度低；码率反而 −2.08%，不是“饱和” | 改为“未达阈值/信号未触发”；VMAF 是否饱和留待分辨率模型复核 |
| Q3 | P2 | spec 06 L100 | 阈值翻转证据 `assets/multigen/chain_crf30.json` 在 gitignore 的 assets 下，未进 `results/demo` 也不受版本控制，且 spec 未给复现命令 | 移入 `results/demo/multigen_crf30.json` 或加 tracked 记录与复现命令 |
| Q4 | P3 | spec 06 L87 | 将 “首次导出是主要损失” 当作已分解结论；source 本身是 crf8 有损编码，只能测对 source 的相对差 | 改为 “相对 source，首代差距大、后续累积漂移小；不能分解 source 编码损失” |
| Q5 | P3 | spec 06 L91、L109 | 将码率膨胀/下降归因于 “噪声被抹平后更好压”，缺直接噪声测量或对照 | 标注为待验证假设，删除因果关系口吻 |
| Q6 | P3 | spec 06 L106 | “阈值灵敏度与源编码 crf 强相关”：未做 source CRF 扫描（仅一个 source crf8） | 改为“可能与源 CRF 有关，本文未测”，或补扫描 |
| Q7 | P3 | spec 07 L74 | “x264/x265 单遍 ABR 欠码率” 对 x265 近目标不准确 | 分编码器表述（见 §2） |

## 6. README 差异清单

- 一致：L30 multigen 数值、L31 数值、L38 verify_all 71 PASS、L115 码率 caveat 正确。
- 需改：L43 覆盖口径（Q1）、L116 “饱和”措辞（Q2）、L31 “nvenc” 标签歧义（建议写 nvenc-H.264，P3）。
- 未改 README 或其他 tracked 文件；本报告新增于未跟踪 `docs/verify-round2/`。

## 7. 下一步/集成建议

1. 按 Q1 补 verify_all 对 hwenc/multigen 的最小重算适配；在此之前报告站/README 不要暗示这两项已被 analyzer 重算覆盖。
2. 将 crf30 隔离证据纳入 tracked results；否则干净 checkout 只能复现 clean/chain，无法复核 “crf30 阈值翻转”。
3. 文档修订优先 Q2（README L116）与 L43；其余按下一版 spec 文案整理。
4. 保持现有实际码率、VMAF 上限 caveat；统计口径明确后，不改变 PASS 结论。
