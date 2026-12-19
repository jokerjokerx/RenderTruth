# 05 · 音频真实性（重采样 / 削波 / 声道映射）

**问题**：导出文件标称 48 kHz 立体声时，解码后的波形是否真的保持原素材的采样率、动态范围、声道映射和频带？还是发生了隐藏重采样（44.1 kHz 往返）、削波、声道互换/坍缩、位深或编码降级？

## 素材

`assets/audio/source.wav` — 48 kHz / 立体声 / 16-bit PCM / 2.6 s（124800 采样）/ 采样峰值 -0.265 dBFS，由 `python tools/gen_audio.py` 确定性生成（两次运行 sha256 相同）。

- 0.00-1.00 s 左声道：对数（指数）扫频 100 Hz -> 23.5 kHz，幅度 0.5，首尾 2 ms 余弦淡入淡出；右声道 0.35-0.40 s 有 1 kHz 短促音（幅度 0.5）。扫频含 22.05 kHz 以上内容。
- 1.30-1.70 s：双声道 440 Hz 反相，幅度 +/-0.5。
- 1.72 s：双声道单采样冲击 +0.8。
- 1.80-2.50 s：双声道 500 Hz 正弦 x 0.97（不削波；PCM16 最大绝对采样 0.96997）。
- 2.50-2.60 s：静音。

`python tools/gen_audio.py --demo-exports` 会用 ffmpeg 生成 4 个对照导出（参数固定）：

| 文件 | 生成方式 | 用途 |
|---|---|---|
| `assets/audio/export_true.flac` | `-c:a flac -sample_fmt s16 -compression_level 5` | 真对照：PCM→FLAC 无损重编码，保持 48 kHz / 立体声 / 16-bit |
| `assets/audio/export_fake_resample.wav` | 先 `-ar 44100 -c:a pcm_s16le` 到临时 WAV，再 `-ar 48000 -c:a pcm_s16le` | 假重采样：最终仍 48 kHz，但 44.1 kHz 往返清掉 22.05 kHz 以上内容 |
| `assets/audio/export_fake_clip.wav` | `-af volume=2.0 -c:a pcm_s16le` | 假削波：0.97 x 2 -> 截顶 |
| `assets/audio/export_fake_swap.wav` | `-af "pan=stereo|c0=c1|c1=c0" -c:a pcm_s16le` | 假换声道：左右互换，元数据不变 |

设计注意：扫频只在左声道。参考素材的 L/R 零延迟相关是 0.633（不是 0，来自 1.8-2.5 s 双声道同相 500 Hz 与冲击）；±20 ms 内最优跨声道相关可达 0.849（±384 采样 = 4 个 500 Hz 周期）。所以换声道判定必须相对参考矩阵。

## 音频专用依赖

音频频谱使用 SciPy 的 Welch 算法。运行本实验前，请在执行分析命令的 Python 环境中安装：`python -m pip install numpy scipy`，并确认 FFmpeg/ffprobe 可用。仅运行 FPS 对照不需要 SciPy。

## 步骤

1. 生成素材与对照导出：`python tools/gen_audio.py --demo-exports`
2. 测真实编辑器：导入 `assets/audio/source.wav`，保持导出 48 kHz / 立体声 / 16-bit（或记录实际参数），保存导出文件，记录软件版本与参数。
3. 分析：

```powershell
python tools/analyze_audio.py EXPORT --ref assets/audio/source.wav
```

CLI 输出纯 JSON；也可 `analyze_audio(path, ref)` 函数调用。

4. 按 `record.py` schema=1 写结果记录（app 写 `ffmpeg (simulated ...)`，export.probe 用 `audio_probe(EXPORT)`，metrics 用分析器完整返回）。已有 4 条 demo：
`results/demo/audio_true.json`、`audio_fake_resample.json`、`audio_fake_clip.json`、`audio_fake_swap.json`。

## 指标

解码：`ffmpeg -map 0:a:0 -f f32le -acodec pcm_f32le -`，不加 `-ar`/`-ac`，保持原生采样率与声道数。1.0 = 0 dBFS。

- **probe**（ffprobe）：`codec`, `sample_fmt`, `sample_rate`, `channels`, `channel_layout`（ffprobe 为空时按声道数归一，原值在 `channel_layout_raw`）, `bits_per_sample`（为 0 时回退 `bits_per_raw_sample`，FLAC 由此得 16）, `bitrate`（流码率优先，否则容器码率）, `format_name`, `lossy`。
- **电平**：`peak_dbfs` / `rms_dbfs`、`peak_linear` / `rms_linear`；`clip_threshold=0.999`；`clip_ratio=mean(|x|>=0.999)`、`clip_count`；`per_channel` 每声道读数。
- **频谱**：各声道 Welch PSD（Hann，`nperseg=min(8192,n)`，`noverlap=n/2`，不去趋势）后对**所有声道求和**（pooled，防换声道误判）：
  - `hf_band_ratio_db = 10*log10(E[22.1-23.45 kHz] / E[>=50 Hz])`，频带严格在 44.1 kHz 奈奎斯特之上；
  - `bandwidth_60db_hz`：最高的 f 使 pooled PSD > max(PSD) - 60 dB。
- **声道相关**（有 ref 时；矩阵 rows=export、cols=ref，上限 8 声道）：`corr_zero_lag`（零延迟 Pearson）、`corr_best` + `best_lag_samples`（±20 ms 内最大互相关及滞后，正 = export 相对 ref 延迟）；`out_lr_corr` / `out_lr_best_corr` 为导出自身 L-R；`ref.out_lr_corr` 为参考。
- **THD（可选）**：`thd_peak_tone` 取 1.8-2.5 s 声道 0 的 Hann rfft，500 Hz 与 2-5 次谐波（各 bin ±2 取峰），`thd_pct = 100*sqrt(sum(H2..5^2))/H1`。
- **vs_ref**：`sample_rate_diff`, `channels_diff`, `peak_dbfs_delta`, `rms_dbfs_delta`, `clip_ratio_delta`, `hf_band_ratio_delta_db`, `bandwidth_drop_hz`（ref - out）, `codec_changed`, `lossy_out`, 相关矩阵。
- **signals**（9 个布尔量，全部相对 ref）：`sample_rate_mismatch`, `channel_count_mismatch`, `channel_layout_mismatch`, `bit_depth_lowered`, `resample_hf_rolloff`, `resample_bandwidth_drop`, `clip_increased`, `channel_swap`, `mono_collapse`。

## 阈值与判定

| signal | 触发条件 | 阈值依据 / 实测 |
|---|---|---|
| `sample_rate_mismatch` | `sr_out != sr_ref` | 元数据信号；本组 4 个导出都 48 kHz -> false |
| `channel_count_mismatch` | `ch_out != ch_ref` | 声道数改变 |
| `channel_layout_mismatch` | 归一化 layout 均已知且不同 | WAV layout=None 不会误报 |
| `bit_depth_lowered` | 双方 bit 均已知且 out < ref | FLAC 16=16 -> false；AAC 无 PCM bits 时 false，查 `probe.lossy` / `vs_ref.codec_changed` |
| `resample_hf_rolloff` | `hf_band_ratio_delta_db < -10 dB` | 真 0；假重采样 -15.534；clip +2.513 |
| `resample_bandwidth_drop` | `bandwidth_drop_hz > 500 Hz` | 真 0；假重采样 1453.1；clip -99.6（带宽增大） |
| `clip_increased` | `clip_ratio_delta > 0.002`（占 0.2% 样本；无 ref 时用 `clip_ratio > 0.002`） | 真 0；假削波 0.18405（45939 个样本） |
| `channel_swap` | out=ref=2 声道且 `c01>0.8 且 c01-c00>0.1` 且 `c10>0.8 且 c10-c11>0.1`（用 `corr_best`） | 真 own 1.0 / cross 0.849；假换声道 own 0.849 / cross 1.0 |
| `mono_collapse` | `out_lr_corr > 0.98` 且 `ref.out_lr_corr < 0.9` | ref 0.633；本组无触发 |

阈值在 `tools/analyze_audio.py` 顶部：`CLIP_THRESHOLD=0.999`、`CLIP_RATIO_DELTA=0.002`、`HF_BAND_HZ=(22100,23450)`、`HF_ROLLOFF_DB=-10`、`BANDWIDTH_60DB_REL_DB=-60`、`BANDWIDTH_DROP_HZ=500`、`CORR_BEST_MIN=0.8`、`CORR_SWAP_MARGIN=0.1`、`MONO_OUT_CORR=0.98`、`MONO_REF_CORR=0.9`、`MAX_LAG_S=0.02`。

判定表：

| 读数 | 含义 |
|---|---|
| 全部 false | 本素材上未检出重采样截止、削波、换声道、声道坍缩、参数改变 |
| `resample_hf_rolloff` / `resample_bandwidth_drop` | 22.05 kHz 以上能量被低通 -> 管线内发生过 44.1 kHz 重采样/低通 |
| `clip_increased` | \|x\|>=0.999 的样本份额显著增加 -> 峰值被削；THD 常同时升高 |
| `channel_swap` | 导出 L 与 ref R 高度相关且明显高于 ref L，反之亦然 -> 左右互换 |
| `mono_collapse` | 导出 L/R 几乎相同而参考不是 -> 坍缩为单声道 |
| 三个 metadata signal | 导出参数相对参考真的变了 |

## 实测数字表

`python tools/analyze_audio.py EXPORT --ref assets/audio/source.wav` 实跑，与 `results/demo/audio_*.json` 一致。

| 文件（ref=source.wav） | probe codec / sr/ch/bits / bitrate | peak dBFS | RMS dBFS | clip_ratio | bw60 Hz | hf_ratio dB | hf delta dB | bw_drop Hz | THD % | 触发 signals |
|---|---|---|---|---|---|---|---|---|---|---|---|
| source.wav（参考） | pcm_s16le / 48000/2/16 / 1536000 | -0.265 | -7.668 | 0.00000 | 23507.8 | -29.497 | 0 | 0 | 0.000 | - |
| export_true.flac | flac / 48000/2/16 / 203784 | -0.265 | -7.668 | 0.00000 | 23507.8 | -29.497 | 0.000 | 0.0 | 0.000 | 无 |
| export_fake_resample.wav | pcm_s16le / 48000/2/16 / 1536000 | -0.265 | -7.683 | 0.00000 | 22054.7 | -45.031 | -15.534 | 1453.1 | 0.000 | `resample_hf_rolloff`, `resample_bandwidth_drop` |
| export_fake_clip.wav | pcm_s16le / 48000/2/16 / 1536000 | 0.000 | -4.131 | 0.18405 | 23607.4 | -26.984 | +2.513 | -99.6 | 22.314 | `clip_increased` |
| export_fake_swap.wav | pcm_s16le / 48000/2/16 / 1536000 | -0.265 | -7.668 | 0.00000 | 23507.8 | -29.497 | 0.000 | 0.0 | 0.000 | `channel_swap` |

补充读数：

- fake_resample：`vs_ref` 中 `codec_changed=false`、`sample_rate_diff=0`、`channels_diff=0`、`peak_dbfs_delta=0`、`rms_dbfs_delta=-0.015`；`corr_zero_lag` 对角 0.998/1.0。
- fake_clip：`peak_dbfs_delta=+0.265`、`rms_dbfs_delta=+3.537`、`clip_ratio_delta=0.18405`、`hf_delta=+2.513`、`bandwidth_drop=-99.6`；THD 从 0 升到 22.314%（500 Hz 的 3、5 次谐波），是削波的独立旁证。
- fake_swap：`corr_zero_lag=[[0.633225,1.0],[1.0,0.633225]]`、`corr_best=[[0.849009,1.0],[1.0,0.849009]]`、`best_lag_samples=[[-384,0],[0,384]]`。
- 真对照：`corr_zero_lag` 对角 1.0、交叉 0.633225；`corr_best` 对角 1.0、交叉 0.849009；lag 矩阵 `[[0,384],[-384,0]]`。
- 另测（探索性，不在 4 条 demo JSON）：同一 source 导出 `-c:a aac -b:a 256k -ar 48000`，`hf_delta=-1.477 dB`、`bw_drop=-11.7 Hz`、`clip_delta=0.0`，9 个 signals 全 false（`probe.lossy=true`，文件码率约 200 kbps）。AAC 256k 48k 真重编码同样不触发。

信号翻转：

| 导出 | 触发集合 | 结论 |
|---|---|---|
| true（FLAC） | 空集 | 全部判据不触发 |
| fake_resample | {resample_hf_rolloff, resample_bandwidth_drop} | 高频截止被检出，其他无误报 |
| fake_clip | {clip_increased} | 削波被检出，其他无误报 |
| fake_swap | {channel_swap} | 换声道被检出，其他无误报 |

## 已知陷阱

- **WAV/FLAC 元数据缺口**：WAV 的 `channel_layout` 常为 None，FLAC 为 stereo；分析器按声道数归一（保留 raw）。FLAC 的 `bits_per_sample=0`，需用 `bits_per_raw_sample=16` 回退。有损流没有 PCM bit depth，`bit_depth_lowered=false` 不代表无损，需看 `probe.lossy` 与 `vs_ref.codec_changed`。
- **有损编码自带低通**：低码率 AAC/MP3/Opus 可能让 22 kHz 以上能量下降，误触发 HF rolloff。正确基线应是同 codec/同码率对照，而不是 lossless 源。AAC 256k 48k 实测仅 -1.5 dB，未触发。
- **声道共用信号抬高互相关**：参考 L/R 零延迟 0.633、best-lag 交叉 0.849；所以换声道规则用“交叉超过自身 0.1 且 >0.8”，不能只用绝对阈值。
- **只用左声道做频谱会被 swap 骗**：sweep 只在左声道；假 swap 后左声道变成右声道，高频似乎消失。因此谱对所有声道求和（声道数不变时 swap 与原谱相等）。
- **最终采样率不同的导出**：`sample_rate_mismatch` 会触发，但波形点对点相关和 HF band 需谨慎解释（输出 44.1 kHz 时奈奎斯特 < 22.05 kHz，HF band 无 bin）。本组最终都 48 kHz，相关矩阵有效。
- **clip 阈值**：0.999 避开近满幅整数舍入；参考源最大 0.96997 所以 clip 基线为 0。dBFS 是 sample peak，不是 true-peak。
- **THD 是辅证**：有损编码、重采样滤波器也会产生谐波；本素材 clip 案例 THD 从 0 跳到 22.314% 可交叉印证，但不作为 clip 主判据。THD 取固定 1.8-2.5 s 左声道段，swap 后该段仍含 500 Hz。
- **阈值只针对本 48 kHz/16-bit WAV 素材与 ffmpeg 8.1.1 校准**；换素材/采样率需重测基线。判据相对参考，不拿 ffprobe 标称当结论。
- **无 ref 模式**：只有 `clip_increased` 用绝对 `clip_ratio>0.002`；其他信号保持 false（无法比较）。

## 下一步

- 加 24-bit / 96 kHz 素材与 24->16 对照，补 `bit_depth_lowered` 正例。
- 加 2->1 声道、双声道复制成同信号的素材，补 `mono_collapse` 正例；加直接导出 44.1 kHz（不回程）验证 `sample_rate_mismatch`。
- 有损 codec 码率扫描（AAC/MP3/Opus），量 HF 截止误报边界，必要时引入同 codec 对照基线。
- 扩到 96 kHz、24-bit、7.1 声道布局；将音频实验正式并入 `record.py` / README（需 lead 协调）。
- 用真实编辑器导出并实测，而不是只有 ffmpeg 模拟。
