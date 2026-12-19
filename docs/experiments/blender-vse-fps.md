# Blender VSE：同样导出 60 fps，源帧和重复位置有何不同？

这是 **Blender 4.3.2 视频序列编辑器（VSE）对合成标记素材的实际导出**。使用后台模式先通过 Blender 自带导入操作保存两个原生工程，再由新的 Blender 进程打开工程并渲染 VSE 时间线。实际输出来自 Blender 的时间线和内置 H.264/FFmpeg 编码器，不是用独立 FFmpeg 命令代替编辑器。没有点 GUI，也没有测试剪映、Premiere Pro 或达芬奇；未改动报告站的 26 条 FFmpeg 演示记录。

同源的 [Kdenlive 后台导出观察](kdenlive-fps-timing.md) 单独记录，不混入下列对照。

## 本次读数

| 输入 / 输出方式 | 输出标称 fps | 解码帧 | 不同帧号 | 有效标记 fps | 相邻帧对重复 |
|---|---:|---:|---:|---:|---:|
| Blender：原生 60 fps → 60 fps | 60 | 120 | 120 | 60 | 0/119（0%） |
| Blender：原生 30 fps → 60 fps | 60 | 120 | 60 | 30 | 60/119（50.42%） |
| 独立 FFmpeg 合成对照：`fps=30,fps=60` | 60 | 120 | 60 | 30 | 60/119（50.42%） |

**不用装 Blender 或 FFmpeg 也能看读数：** [查看 JSON 摘录](evidence/blender-vse-fps.json) · [下载 JSON 文本](evidence/blender-vse-fps.json?raw=1)。这 3 条读数来自两次 Blender 真实导出和独立 FFmpeg 合成对照，包含解码帧数、前 16 个帧号和完整重复区间。这个文件只是测量摘录，不是原视频或原始记录；不能据此单独核验媒体，也不能证明导出来自哪个编辑器。

两种 30→60 对照的**重复总量一样，位置不一样**：Blender 前六个标记为 `0,2,2,4,4,6`，最后标记 118 连续出现三帧（解码索引 117–119，从 0 起算）；FFmpeg 管线是 `0,0,2,2,4,4`，最后标记 118 连续两帧（118–119）。这里只比较这套工作流在给定输入/设置下的输出，不评价软件优劣、插值质量或普通视频真假；近似静止的画面也不能代替已知帧号的判据。

环境和设置：Linux x86-64 / Debian 13，Blender 4.3.2，独立 FFmpeg/ffprobe 7.1.6，RenderTruth 工具 `07649bc`。每路单独工程；同一 `320×180`（方形像素、100%）、60 fps、帧 1–120、两秒。仅一条 Movie Strip：Fit；[Adjust Playback Rate](https://docs.blender.org/manual/en/4.3/video_editing/edit/montage/strips/movie.html) 开启，以保留源时长；不让素材更改工程帧率；无其他变速、效果或音轨。输出 MP4/H.264、Blender 质量 High / 预设 Good、Standard 色彩。导出后使用 `ffprobe -count_frames` 核对视频流、时长和帧数，用 `tools/analyze.py fps` 核对帧号。

## 从仓库复跑

在仓库根目录运行（Bash，先准备 Blender 4.3.x、Python 3.12、NumPy、FFmpeg/ffprobe 和 libx264）。脚本创建原生工程；`--disable-autoexec` 禁止工程加载时的自动脚本。输出只进入新的临时目录。

```bash
work=$(mktemp -d)
python tools/fps_demo.py --out-dir "$work/media"
ffmpeg -v error -nostdin -n -i "$work/media/native-60.mp4" \
  -vf fps=30 -an -c:v libx264 -crf 12 -pix_fmt yuv420p "$work/media/source-30.mp4"
blender -b --factory-startup --disable-autoexec --python-exit-code 7 \
  --python docs/experiments/blender_vse_fps.py -- "$work"
blender -b --disable-autoexec "$work/native-60.blend" --render-anim
blender -b --disable-autoexec "$work/source-30.blend" --render-anim
python tools/analyze.py fps "$work/exports/blender-native-60.mp4"
python tools/analyze.py fps "$work/exports/blender-source-30.mp4"
python tools/analyze.py fps "$work/media/duplicated-30-to-60.mp4"
```

两次 Blender 日志都记录了读回对应 `.blend`，以及 `Append frame 1` 到 `Append frame 120`。用以上命令从空目录独立复跑，三份合成文件字节一致、Blender 两路压缩视频流和解码帧的 SHA-256 都一致，且帧号位置相同；MP4 **文件**摘要不同，`ffprobe` 显示容器 `date` 标签记录了不同的导出时间。不同环境的编码结果也可能变化，文件摘要认原件，帧序列和指标用于复跑对照。

## 首次测量的摘要（SHA-256）

| 项目 | 原生 60 → 60 | 原生 30 → 60 |
|---|---|---|
| 输入 MP4 | `54ed0193f9e6d3bd95925eaed8261149074737370350ccdee2cd348b038435cb` | `a438f702f7ab2c6a1fbb363b48f81f6e044998a8132f7b12f9716b1d6fbd98a6` |
| Blender 输出 MP4 | `c371227afdce7758be0933127e1706d56c8b210af44cb9d95b6e5b70f2c5a384` | `3abe8404fa022892cb12c3c99eba92122c38d82d544ca8db12eb7885c84af903` |
| Blender 输出压缩视频流 | `83361c41ecb0ee7406a4b6e39f412b6d9e21efd4cc56d87c21b3cb4e79172c8b` | `5454dfc44772971327ddb1d89531a64596f95667a56072138d2c77decb139514` |
| 原始 `record.py` 结果 JSON | `6f0adea0c16b2efbc781488237f46fdf1ecc854f41ff9f2f40d954f9dfbb45d6` | `c7c2eab1390fc8e200dedba4e9bbebdc0d6edbce2b05088edc8b937250ffb132` |

压缩流摘要可用 `ffmpeg -v error -i <导出文件> -map 0:v -c copy -f hash -hash sha256 -` 检查；独立 FFmpeg 合成对照原件摘要为 `57bf804367a5284ae348acb26d27df9eb42bf21830ed790d32362a99163df340`。本页不随仓库提交媒体、工程、原始日志或原始记录 JSON。[公开 JSON](evidence/blender-vse-fps.json) 只是摘录。已有原件时，可用 `sha256sum`（Linux）或 `Get-FileHash -Algorithm SHA256`（PowerShell）计算相应文件摘要，再与摘录的 `input_mp4_sha256`、`output_mp4_sha256` 和 `original_record_sha256` 逐项核对。最后一个字段指原始记录文件，**不是**摘录自身的摘要；没有原件时只能读结果，不能完成这一步。
