# Round 2 独立审计：音频实验

- 仓库：`<repo-root>`（Git commit `c517bdf`）
- 审计对象：`specs/05-audio.md`、`tools/gen_audio.py`、`tools/analyze_audio.py`、`results/demo/audio_*.json`、`results/demo/verify_report.json`、`tools/verify_all.py`、`README.md` 实验 #5 行
- 方式：只读既有 tracked 文件；临时文件只写 `%TEMP%\rt_audio_audit_*`，并在脚本 `finally` 中清理；未改 `assets/` 或任何 tracked 文件。

## 结论

**PASS**。未发现严重问题。

- 四条 demo record 的导出/输入 SHA256 均与实际文件一致；用当前 `analyze_audio.py` 重算后，`fresh == record["metrics"]` 完全相等，`verify_all.compare_metrics` 也是 64 leaves、0 mismatch。
- 现有 `results/demo/verify_report.json` 中 13 条 audio 断言全部 PASS；总览为 72 assertions、71 PASS、0 FAIL、1 SKIP，唯一 SKIP 是 `schema:regression_demo.json`，不是音频。
- 次要发现只有两项：反相换声道/反相单声道是现有正向判据的覆盖盲区；`verify_all` 未把音频素材列入必需项，音频导出缺失时 recompute 会 SKIP 而不是 FAIL。

## 复核命令

从仓库根目录用 `pwsh` here-string 管道给 `python -`：

1. 重算四条 record：

   ```
   python -  # import analyze_audio as AA
   # fresh = AA.analyze_audio(export_path, source_path)
   # fresh == record["metrics"]
   # sha256(export) == record["export"]["sha256"]
   ```

   对 `audio_true`、`audio_fake_resample`、`audio_fake_clip`、`audio_fake_swap` 都执行了；输入和输出的 SHA256 都匹配记录。

2. 调 verify_all 的辅助函数检查现记录：

   ```
   python -  # import verify_all as V
   # V.validate_record(rec)
   # V.classify_demo_name(json_path.stem)
   # V.trigger_of(rec)
   # V.compare_metrics(rec["metrics"], fresh)
   ```

   没有直接运行 `python tools/verify_all.py`，以免改写 tracked 的 `results/demo/verify_report.json`。

3. 临时测试反相信号与有损编码：

   ```
   python -  # soundfile 写 WAV；ffmpeg 编码；AA.analyze_audio(...)
   ffmpeg -y -v error -i assets/audio/source.wav -c:a aac -b:a 64k -ar 48000 out.m4a
   ffmpeg -y -v error -i assets/audio/source.wav -c:a aac -b:a 256k -ar 48000 out.m4a
   ffmpeg -y -v error -i assets/audio/source.wav -c:a libmp3lame -b:a 128k out.mp3
   ffmpeg -y -v error -i assets/audio/source.wav -c:a libopus -b:a 128k out.ogg
   ```

   构造的 WAV：`swap_only`、`swap_invert_both`（L=-refR, R=-refL）、`mono_inphase`（L=R=refL）、`mono_antiphase`（L=refL, R=-refL）、`both_invert`。

4. 读取 `results/demo/verify_report.json`，过滤 audio 相关 case；PowerShell `Select-String` 只用于核对引用行号。

## 逐条重算结果

源文件 SHA256 为 `419a7458d13cb53e0d245a0d606f1b0dd1fd0508b4c811affbc963b9e3fb211d`。

| record | fresh signals | hf_delta (dB) | bw_drop (Hz) | clip_ratio | corr_best | record vs fresh | SHA256 |
|---|---|---|---|---|---|---|---|
| `audio_true.json` | 无 | 0.0 | 0.0 | 0.0 | [[1.0, 0.849009], [0.849009, 1.0]] | 相等 | 均匹配 |
| `audio_fake_resample.json` | `resample_hf_rolloff`, `resample_bandwidth_drop` | -15.534 | 1453.1 | 0.0 | [[0.998177, 0.851613], [0.849011, 0.999999]] | 相等 | 均匹配 |
| `audio_fake_clip.json` | `clip_increased` | +2.513 | -99.6 | 0.18405 | [[0.963015, 0.729999], [0.812062, 0.964771]] | 相等 | 均匹配 |
| `audio_fake_swap.json` | `channel_swap` | 0.0 | 0.0 | 0.0 | [[0.849009, 1.0], [1.0, 0.849009]] | 相等 | 均匹配 |

补充读数：

- `audio_true`：probe 为 `flac` / 48000 Hz / 2ch / `bits_per_sample=16` / `bits_per_raw_sample=16` / `lossy=false`；peak=-0.265 dBFS，RMS=-7.668 dBFS，THD=0.0%。
- `audio_fake_clip`：`clip_count=45939`，peak=0.0 dBFS，RMS=-4.131 dBFS，THD=22.314%，`clip_ratio=0.18405`。
- `audio_fake_swap`：`best_lag_samples=[[-384, 0], [0, 384]]`；`corr_zero_lag` 和 `corr_best` 的交叉项均为 1.0。
- `audio_fake_resample` 与 true 的输出 probe 都是 48 kHz/2ch/16-bit PCM WAV，`codec_changed=false`；主要差异是 HF/带宽，RMS 差 -0.015 dB。
- `verify_all.compare_metrics` 四条均为 **64 leaves / 0 mismatch**。

## 与 README/记录的对照

音频实验是 **README.md:29**（实验 #5 行）。需求所写“README 第 5 行”按字面对应 README.md:5 的使命说明，不含音频数据；本报告按实验 #5 行核对。

| README 声称 | 复算 | 结论 |
|---|---|---|
| 真 `0 条` | `audio_true` signals = [] | PASS |
| 重采样 `hf −15.5 dB` | -15.534 dB | PASS（四舍五入） |
| 重采样 `bw −1453 Hz` | 1453.1 Hz | PASS |
| 削波 `clip_ratio 0.184` | 0.18405 | PASS |
| swap `cross 1.0` | `corr_best` 交叉 = 1.0 | PASS |
| 四个 demo 的 SHA256 | 与实际文件一致 | PASS |

`specs/05-audio.md:59-69` 的阈值表、`:86-100` 的实测表一致；`:100` 的 AAC 256k 探索值（hf=-1.477 dB、bw_drop=-11.7 Hz、9 signals 全 false）也复现。

## verify_all 音频覆盖

`results/demo/verify_report.json` 中 audio 有关的 13 条断言全部 PASS：

- `analyzer-smoke:analyze_audio.py`：1 条
- `schema:audio_*.json`：4 条
- `demo-consistency:audio_*.json`：4 条（true 期望 False、fake 期望 True，由 `metrics.signals` 的 issue polarity 判定）
- `demo-recompute:audio_*.json`：4 条（各 64 leaves）

汇总：`72 assertions / 71 passed / 0 failed / 1 skipped`，overall PASS；唯一 skip 是 `schema:regression_demo.json`。

**次要发现**：`tools/verify_all.py:62-67` 的 `NEEDED_ASSETS` 只有 pseudo4k/fps/color 的 4 个素材，不含 `assets/audio/*`；`verify_all.py:730` 在 export 文件不存在时将 `demo-recompute` 记为 SKIP。因此四个 audio 导出全部缺失时，schema/一致性仍可能通过、recompute 只是 SKIP，整体不会 FAIL。verify_all 也没有音频专用断言（例如 true 应为空、fake 应触发指定信号、数值应等于记录）。建议将音频素材/导出加入必需清单，或新增音频专用断言。

## 反相信号/阈值边界实测

`channel_swap` 与 `mono_collapse` 使用有符号、正向相关阈值：`c01>0.8 且 c01-c00>0.1`、`c10>0.8 且 c10-c11>0.1`；`mono_collapse` 要求 `out_lr_corr>0.98` 且参考声道相关 `<0.9`。

| 构造（输出相对 source.wav） | signals | 关键读数 | 解读 |
|---|---|---|---|
| `swap_only`：L=refR, R=refL | `channel_swap` | corr_best 交叉 1.0，自身 0.849009 | 正例可检出 |
| `mono_inphase`：L=R=refL | `mono_collapse` | out_lr=1.0 | 正例可检出 |
| `swap_invert_both`：L=-refR, R=-refL | 无 | corr_best=[[-0.849009,-1],[-1,-0.849009]] | 反相换声道漏报 |
| `mono_antiphase`：L=refL, R=-refL | 无 | out_lr=-1.0 | 反相单声道漏报 |
| `both_invert`：L=-refL, R=-refR | 无 | corr_best=-1 / -0.849009 矩阵 | 没有全局极性反转判据 |

这些反向变体不会误触发正向判据（没有 false positive）。如果把“反相换声道”或“反相单声道”也算作应检出的缺陷，则它们是现有 9 个信号之外的覆盖盲区，属于次要/边界问题。现有 demo 的三种 fake 都是正向错误，阈值工作正常。

## 有损低通误报说明评估

`specs/05-audio.md:114` 与 `README.md:118` 说明：低码率有损编码可能让 22 kHz 以上能量下降，从而误触发 HF rolloff；正确基线应是同 codec、同码率对照。实测复现：

| 临时导出 | probe | signals | hf_delta dB | bw_drop Hz |
|---|---|---|---|---|
| AAC 64k / 48k | aac, lossy=true | HF + 带宽两项 | -82.475 | 11490.2 |
| AAC 256k / 48k | aac, lossy=true | 无 | -1.477 | -11.7 |
| MP3 128k | mp3, lossy=true | HF + 带宽两项 | -87.222 | 6890.6 |
| Opus 128k | opus, lossy=true | HF + 带宽两项 | -73.896 | 3398.4 |

结论：有损编码低通可能误报的说明是合理的；AAC 256k 本次也没有触发。建议文案不要写成“lossy=true 必然不触发”，因为边界取决于素材、编码器和码率；码率扫描/同 codec 基线是正确方向。四个 demo 都是 PCM/FLAC，不存在该误报。

## 确定性 re-generation

用既有 `tools/gen_audio.py` 的构建逻辑在 `%TEMP%` 重生成 source + 4 个导出，5 个文件 SHA256 均与 `assets/audio/` 下 tracked 文件相同：

- source: `419a7458d13cb53e0d245a0d606f1b0dd1fd0508b4c811affbc963b9e3fb211d`
- true: `977be03a6ca4100a48fbdec2a58d202d4853a2c9d6fde3f3fdacbd29e6a30238`
- fake_resample: `135f5e4cfbe824298ab7bd1ee741b14364b55dbea5ca3075d71652d0992de9bc`
- fake_clip: `9203d660c5f9945a0698df66633bb31049f05a246b085a27134f35824f0cb669`
- fake_swap: `e202ce3706fec2c81820c49a8a69e86f2b2f276be74bda5314e8d687908d6460`

未覆盖写入 `assets/`；临时目录已删除。

## 问题清单

### 严重

无。

### 次要

1. **反相信号覆盖盲区**：`swap_invert_both` 和 `mono_antiphase` 均不触发任何信号；`channel_swap`/`mono_collapse` 的 signed-positive 判据捕获不到反相版本。若按 spec 的正向相关定义，当前行为符合定义；若产品上应检出反相，可增加极性判据或新信号，但不要改变现有 9 个正向信号的语义。现状不影响 demo 数据。
2. **verify_all 音频守卫不足**：`NEEDED_ASSETS` 不含 `assets/audio/*`；导出缺失时 `demo-recompute` 会 SKIP 而不会 FAIL；无音频专用断言。建议把四个音频导出加入必需清单，并增加 true/fake 信号与 `fresh == metrics` 断言。

### 文案/小差异

- 需求写“README 第 5 行”，实际音频数值在 **README.md:29**（实验 #5 行）；README.md:5 是使命说明。无数据差异。
- README 的四舍五入（-15.5/-1453/0.184/1.0）与精确读数（-15.534/1453.1/0.18405/1.0）一致，无需修改。
- 有损编码说明合理，但建议明确写成“低码率/特定 codec 可能误报；AAC256 是本素材下未触发的点”，避免被理解为 lossy 输出永不触发。

## 建议给 lead 的集成动作

1. 将音频的四个 `assets/audio/export_*` 加入 `verify_all` 缺失素材检查；音频导出缺失时整体应 FAIL，而不是让 recompute SKIP。
2. 在 `verify_all` 增加音频专属断言：true 的 `signals` 为空、三个 fake 各自只触发预期信号、`fresh == metrics` 深度比较、SHA 校验。
3. 非必须：若未来识别反相类失败，可在 `analyze_audio.py` 增加独立极性/反相判据，保持现有 9 个正向信号不变，避免破坏现有 record 和阈值。

## 附：未修改声明

- 未修改任何 tracked 文件，未重新生成或覆盖 `assets/audio/`。
- 仅新增本报告 `docs/verify-round2/hdr-audits-audio.md`（任务要求的 untracked 新文件）。
- 临时文件前缀 `rt_audio_audit_`，已清理。
