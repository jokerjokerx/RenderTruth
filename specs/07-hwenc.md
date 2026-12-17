# 07 · 硬件编码 vs 软件编码（NVENC / x264 / x265）

**问题**：同一台机器、同一段 1080p30 素材、同一目标码率 6 Mbps 下，NVENC 与 libx264/libx265 的实际码率、质量和编码耗时差多少？

## 素材

`assets/hwenc/source.mp4`：1920x1080，30fps，80 帧（2.666667s），H.264 CRF 4（preset medium，GOP 60），yuv420p，bt709，limited range。83,083,908 字节，约 249.25 Mbps。sha256：`51270144489a021b584be6cc2a3b430797b3cbcd5e2fbf3fad6d0c8423971412`。

生成命令 `python tools/exp_hwenc.py --gen-source`，随机种子 20261216。画面有渐变背景、4px 棋盘格滚动、最高 0.42 cycles/px 的 zone plate、30 个移动几何图形、文字面板和帧号、每帧 sigma=6.0 的高斯噪声。

source.mp4 是 CRF 4 的有损 H.264。所有指标相对它计算，绝对分数含源自身损失，不可跨实验比较。`assets/` 被 `.gitignore` 忽略；复现前先重建素材。

## 步骤

1. 生成源：

```powershell
python tools/exp_hwenc.py --gen-source
```

2. 探测：`ffmpeg -f lavfi -i testsrc=duration=0.1:size=1280x720:rate=30 -c:v ENC -f null -`，使用 `-loglevel error`。返回码 0 且 stderr 为空才算可用，否则写 `skipped: true` 记录。本机 libx264、libx265、h264_nvenc、hevc_nvenc 通过；h264_qsv/hevc_qsv 因 MFX session -9 失败，未比较。

3. 四次编码：

```powershell
python tools/exp_hwenc.py --encoder libx264 --bitrate 6M --out results/demo/hwenc_sw_h264.json
python tools/exp_hwenc.py --encoder h264_nvenc --bitrate 6M --rc cbr --out results/demo/hwenc_nvenc_h264.json
python tools/exp_hwenc.py --encoder libx265 --bitrate 6M --out results/demo/hwenc_sw_h265.json
python tools/exp_hwenc.py --encoder hevc_nvenc --bitrate 6M --rc cbr --out results/demo/hwenc_nvenc_h265.json
```

公共参数（脚本拼接）：`-map 0:v:0 -an -sn -dn -b:v 6M -maxrate 6M -bufsize 12000000 -g 250 -pix_fmt yuv420p -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv -movflags +faststart`。

各编码器参数：

- libx264：`-preset medium`，单遍 ABR；
- h264_nvenc：`-preset p4 -tune hq -rc cbr -minrate 6M`；
- libx265：`-preset medium -tag:v hvc1`，单遍 ABR；
- hevc_nvenc：`-preset p4 -tune hq -rc cbr -minrate 6M -tag:v hvc1`。

GOP 250 在 30fps 下约 8.33s，对 80 帧短片基本只有一个关键帧。编码耗时是完整 ffmpeg 进程 wall time（含解码源、色彩转换、编码、封装），取 3 次中位数，不含质量测量。

4. 测量（相对 source.mp4）：

- ffprobe：流参数和实际码率；
- VMAF：ffmpeg `libvmaf`，模型 `vmaf_v0.6.1`，`n_threads=8`；
- PSNR：ffmpeg `psnr` 滤镜的 average（dB）；
- SSIM：ffmpeg `ssim` 滤镜的 All；
- 汇总：`python tools/exp_hwenc.py --compare results/demo --out results/demo/hwenc_compare.json`。

## 指标

硬件：RTX 3060 Laptop GPU，驱动 610.62，6144 MiB；同机另有 AMD Radeon Graphics 集显。软件：Windows 11（`Windows-11-10.0.26320-SP0`），Python 3.14.3，ffmpeg 8.1.1-essentials（gyan.dev）。记录：`results/demo/hwenc_sw_h264.json`、`hwenc_nvenc_h264.json`、`hwenc_sw_h265.json`、`hwenc_nvenc_h265.json`。

| 编码器 | 参数 | 目标 | 实际 Mbps | VMAF mean/min | PSNR avg dB | SSIM all | 文件字节 | 耗时 s（fps） |
|---|---|---|---:|---|---:|---:|---:|---:|
| libx264 | medium, ABR, GOP 250 | 6M | 3.804 | 97.1855 / 94.6054 | 34.852 | 0.820091 | 1,269,667 | 2.4183（33.08） |
| h264_nvenc | p4, tune hq, CBR | 6M | 6.176 | 99.0171 / 96.4807 | 35.352 | 0.825816 | 2,060,438 | 1.1739（68.15） |
| libx265 | medium, ABR, GOP 250, hvc1 | 6M | 5.807 | 98.5450 / 94.8862 | 35.390 | 0.827890 | 1,940,024 | 6.9581（11.50） |
| hevc_nvenc | p4, tune hq, CBR, hvc1 | 6M | 6.838 | 98.9959 / 96.3064 | 35.583 | 0.832860 | 2,281,329 | 1.1856（67.48） |

候选（NVENC）减基线（libx264/libx265），正数表示硬件更高：

| 编码族 | 基线 | 候选 | ΔVMAF | ΔPSNR avg dB | ΔSSIM all | 大小差 | 耗时比 | 实际码率差 |
|---|---|---|---:|---:|---:|---:|---:|---:|
| H.264 | libx264 medium | h264_nvenc p4 CBR | +1.8316 | +0.4996 | +0.0057 | +62.282% | 2.060x | +2.372 Mbps |
| HEVC | libx265 medium | hevc_nvenc p4 CBR | +0.4509 | +0.1931 | +0.0050 | +17.593% | 5.869x | +1.031 Mbps |

## 判定

- NVENC 本机可用并跑通，四次实验均未跳过。
- 速度：H.264 NVENC `1.1739s` 对 x264 medium `2.4183s` 为 **2.06x**；HEVC NVENC `1.1856s` 对 x265 medium `6.9581s` 为 **5.87x**。片长仅 2.67s，不能外推到长片。
- 不是等实际码率对比：libx264 只跑到 3.804 Mbps（目标的 63%），NVENC 6.176 Mbps；libx265 5.807 Mbps，hevc_nvenc 6.838 Mbps（超过 6M）。质量差值混有更高实际码率，不能当作 NVENC 压缩效率更高。
- 只能得出：同目标 6M 和上述参数下，NVENC 更快，实际码率更高，VMAF/PSNR/SSIM 也更高；x264 明显低于目标（63%），x265 接近目标（97%）但仍低于 NVENC。
- 仅同机、同素材、同 ffmpeg 构建有效。换 GPU 型号/驱动/NVENC 版本、CPU、ffmpeg 编译、素材、帧数或码率控制都不能直接比较。

## 已知陷阱

- **目标码率不是实际码率**：`-b:v 6M` 是目标或上限。短片的 VBV 初始状态、单遍 ABR、收敛速度、只有一个 GOP 都会造成偏差；以 ffprobe 的实际 stream bit_rate 为准。
- **NVENC 的 CBR 不严格恒定**：h264_nvenc 6.176，hevc_nvenc 6.838；同一组参数不保证跨编码器一致。
- **VMAF 依赖参考和模型**：模型 `vmaf_v0.6.1`；不同参考、模型、分辨率不可比。不同机器的 libvmaf 版本也可能不同。
- **PSNR average 是滤镜定义的平均**；要严格按 Y/U/V 看 JSON 里 `psnr_y_db`、`ssim_y` 等字段。
- **耗时含 CPU 侧解码和启动开销**，NVENC 只加速编码；80 帧短片里启动和 GPU 频率波动会影响比值。用 3 次中位数，不泛化单次数字。
- 本机 QSV 因 `Error creating a MFX session: -9` 失败，未比较。HEVC 使用 `hvc1` 标签，旧设备兼容性仍需验证。
- `.gitignore` 忽略 `assets/`，产物不进版本库。记录 JSON 存相对路径和 sha256，复现前先重建素材。

## 下一步

- 做**等实际码率**对比：用 2-pass 或收敛 ABR 对齐实际码率，或让 NVENC 用等价 CQ 扫多个码率点，画码率-VMAF 曲线并算 BD-rate。
- 片长加到 10-30s，覆盖多个 GOP 和场景切换。
- 多码率（3M/6M/12M）和多 preset（x264 fast/medium/slow，NVENC p1-p7），量化硬编设置差异。
- 集成建议：让 `tools/record.py` 支持 encoder_probe、ffmpeg_command、median_runs 和实际码率与目标码率偏差字段；目前 hwenc 用独立记录脚本。
