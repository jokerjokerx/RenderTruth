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
- `frames_with_changed_token`、`repeat_token_ratio`（相邻帧 token 相同的比例）；
- `effective_content_fps = frames_with_changed_token / duration`；
- `pixel_duplicate_ratio`（相邻帧平均绝对差 < 1 的比例，交叉验证）；
- `missing_tokens`（0..119 中没出现过的帧号）、`non_monotonic_token_steps`（帧号回退/不增的步数）。

## 判定

| 输出 token 序列 | 意义 |
|---|---|
| 0,1,2,…,119 | 真 60fps（`repeat_token_ratio ≈ 0`） |
| 0,0,2,2,4,4,… | 30fps 内容每帧重复两次 → 有效 30fps |
| 缺失 token | 丢帧 |
| 帧号回退 | 重排/变速 |

实测（ffmpeg 模拟）：真 60fps → `repeat_token_ratio 0.0084`，`effective_content_fps 59.5`；`fps=30` 再 `-r 60` → `0.5126`，`29.5`。

### signals（metrics.signals，全部 bool）

| 信号 | 触发条件 | 真导出 | 30fps 伪 60fps |
|---|---|---|---|
| `duplicate_frames_gt_5pct` | `repeat_token_ratio > 0.05` | false | true |
| `content_fps_below_90pct_of_nominal` | `effective_content_fps < 0.9 × 标称 fps` | false | true |
| `non_monotonic_token_steps` | `non_monotonic_token_steps > 0` | false | true |

注意：把 30fps 源导出为 60fps 出现重复帧是合理的（源本身只有 30fps）。本测试的源是原生 60fps，因此出现重复就只能归因于软件自身的重采样/丢帧。

## 已知陷阱

- 若软件把 60fps 源按 24/30fps 重采样再补回 60fps，token 序列会跳到不规则（例：0,0,0,2,2,2,…），`non_monotonic`/`missing` 可提示。
- token 区域在极低码率下可能糊掉；先确认 `tokens_first16` 可读、`unique_tokens > 1`。
- 编码器会把完全相同的两张帧压成 skip 帧，但解码后像素仍相同，因此 token 判定可靠。
- 变帧率（VFR）导出：需另看 `r_frame_rate` vs `avg_frame_rate` 与真实 PTS。

## 下一步

- PTS 时间戳级验证（每帧 token 带 PTS 期望值）。
- 变帧率（VFR）导出：时间轴上的真实时长与帧数。
