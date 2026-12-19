# 02 · 帧率真实性（重复帧检测）

**问题**：标称 60fps 的导出，是否真的包含 60 张不同画面？还是 30fps 内容每帧重复两次、或丢帧/重排？

## 素材

`assets/fps/source_60fps.mp4` — 1280×720, 60fps, 2s（120 帧），libx264 crf 12, gop 60。

- 每帧左上角有 10 个 56px 方块 = 10-bit 二进制帧号 token（白=1，黑=0）。
- 画面另有移动色条与移动方块（真实运动），保证帧间有非 token 的像素变化。
- token 位于固定归一化坐标，分析器按输出分辨率等比缩放，因此 720p/1080p/4K 导出都能读。

## 步骤

1. 把 `source_60fps.mp4` 导入被测编辑器，时间线 60fps，导出 60fps（编码器/码率固定）。
2. 记录导出参数。
3. 运行：

```powershell
python tools/analyze.py fps EXPORT.mp4
```

## 指标

- 逐帧解码 gray，读 10-bit token 序列；
- `frames_with_changed_token` 是相邻帧之间 token 发生变化的次数，不包含首帧。若解码了 N 帧，有 N−1 对相邻帧；
- `repeat_token_ratio` = token 相同的相邻帧对数 / 相邻帧对总数；少于两帧时约定为 0（没有可观察到的重复）；
- `effective_content_fps` = 连续相同 token 的段数 / `fps_timing.duration_seconds`；非空视频的段数为 1 + `frames_with_changed_token`，因为首帧也算一段；
- `pixel_duplicate_ratio`（相邻帧平均绝对差 < 1 的比例，交叉验证）；
- `missing_tokens`（0..119 中没出现过的帧号）、`non_monotonic_token_steps`（帧号回退/不增的步数）。

`fps_timing.source` 指明分母来源：`video_stream` 使用所选视频流的 `duration_ts × time_base` 或其秒数时长，不受尾部音频和非零视频起点影响；`container_fallback` 表示流时长缺失，使用整个文件的时长，音频更长时可能低估；`unknown` 表示二者都不可用，有效 fps 返回 `null`。不从标称 fps 猜测变帧率时长，也不新增全流扫描。原有 `metrics.duration` 仍是用于兼容的容器时长。

## 定位重复发生在哪几帧

查看 `repeat_token_runs`。例如导出的帧号依次为 `10,11,11,11,12`，结果是：

```json
[{"token": 11, "start_frame": 1, "end_frame": 3, "repeat_pairs": 2}]
```

这里的 1 到 3 是导出视频**解码顺序**的帧索引，从 0 开始、包含两端，不是素材自带的帧号。索引 1 是这段的第一张画面，索引 2、3 各与前一帧的 token 相同，所以有 2 对重复。相同 token 中途消失又出现会分两段；没有相邻重复时返回 `[]`。无法读取的 token 不构成区间。旧报告缺少此字段表示未测，而非零次重复。版本比较保留对整体重复率的门槛，但不把定位坐标移动本身算作回归。

分析器保留视频帧的原始次序，不按标称帧率补帧；不输出起止秒数，尤其不要用变帧率视频的标称 fps 换算时间。该指标只适用于带有本实验帧号方块的素材；普通视频里的静止画面不是导出器出错的证据。需在普通视频中按画面变化定位冻结片段，可参考 [FFmpeg freezedetect](https://ffmpeg.org/ffmpeg-filters.html#freezedetect)，它测量的并不是 token 重复。

## 判定

| 输出 token 序列 | 意义 |
|---|---|
| 0,1,2,…,119 | 真 60fps（`repeat_token_ratio ≈ 0`） |
| 0,0,2,2,4,4,… | 30fps 内容每帧重复两次 → 有效 30fps |
| 缺失 token | 丢帧 |
| 帧号回退 | 重排/变速 |

FFmpeg 合成对照（2 秒，120 帧）：原生 60fps 有 0/119 对重复，`repeat_token_ratio = 0`，`effective_content_fps = 60`；先转 30fps 再重复补到 60fps，有 60/119 对重复（`0.5042`），有效帧率为 30。

旧版把首帧误计为一次重复，同时漏算首帧对有效帧率的贡献。`results/demo/fps_*.json` 和由它们生成的静态报告保留了历史结果：`0.0084 / 59.5` 和 `0.5126 / 29.5`。比较新旧导出时请用同一版分析器重测两份文件；这些数据都不是剪映等真实编辑器的导出。

### signals（metrics.signals，全部 bool）

| 信号 | 触发条件 | 真导出 | 30fps 伪 60fps |
|---|---|---|---|
| `duplicate_frames_gt_5pct` | `repeat_token_ratio > 0.05` | false | true |
| `content_fps_below_90pct_of_nominal` | `effective_content_fps < 0.9 × 标称 fps` | false | true |
| `non_monotonic_token_steps` | `non_monotonic_token_steps > 0` | false | true |

注意：把 30fps 源导出为 60fps 出现重复帧是合理的（源本身只有 30fps）。本测试用可核验的原生 60fps 帧号素材；发现重复时，先检查源文件、时间线设置和帧号是否可读，再判断原因。

## 已知陷阱

- 若软件把 60fps 源按 24/30fps 重采样再补回 60fps，token 序列会跳到不规则（例：0,0,0,2,2,2,…），`non_monotonic`/`missing` 可提示。
- token 区域在极低码率下可能糊掉；先确认 `tokens_first16` 可读、`unique_tokens > 1`。
- 编码器会把完全相同的两张帧压成 skip 帧，但解码后像素仍相同，因此 token 判定可靠。
- 变帧率（VFR）导出：需另看 `r_frame_rate` vs `avg_frame_rate` 与真实 PTS。

## 下一步

- PTS 时间戳级验证（每帧 token 带 PTS 期望值）。
- 变帧率（VFR）导出：时间轴上的真实时长与帧数。
