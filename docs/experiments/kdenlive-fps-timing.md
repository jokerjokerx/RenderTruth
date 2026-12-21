# Kdenlive 24.12.3 后台导出：视频 2.000 秒，容器不一定是 2.000 秒

两份合成帧号素材经 **Kdenlive 后台实际导出**，每份分别用默认 MP4-H264/AAC 和仅视频预设。Kdenlive 打开原生工程、读取时间线，并自行调用 `kdenlive_render`；没有点击 GUI，也没有用独立 FFmpeg 命令代替导出。没有测试剪映、Premiere Pro 或达芬奇。

[无需安装，查看测量 JSON](evidence/kdenlive-fps-timing.json) · [打开原始 JSON 文本下载](evidence/kdenlive-fps-timing.json?raw=1)。摘录包含完整解码帧号、输入/输出摘要和时长，**不包含视频、工程或日志，也不是可直接运行的复现包**。

| 输入 | 预设 | 视频流时长 | 容器时长 | 不同帧号 | 相邻重复对 |
|---|---|---:|---:|---:|---:|
| 原生 60 fps | 默认 MP4-H264/AAC | 2.000 s | 2.005 s | 120 | 0/119 |
| 原生 60 fps | 仅视频 H.264 | 2.000 s | 2.000 s | 120 | 0/119 |
| 原生 30 fps | 默认 MP4-H264/AAC | 2.000 s | 2.005 s | 60 | 60/119 |
| 原生 30 fps | 仅视频 H.264 | 2.000 s | 2.000 s | 60 | 60/119 |

四份都标称 60 fps、解码得 120 帧。默认预设中，素材本身没音轨，输出却有一条 2.005 秒的 AAC 静音轨；仅视频对照不含音轨。用视频流的 `duration_ts × time_base` 得到四份精确的 2 秒，有效标记帧率分别是 60、60、30、30。如果用带 AAC 的 MP4 容器时长作分母，会算成 59.85 或 29.93。这里的视频流时长口径见 [RenderTruth 的对应实现](https://github.com/jokerjokerx/RenderTruth/blob/b99c7e4aa7a13d10112531987d8372771637224d/tools/analyze.py)。

同一输入的两份导出，完整帧号序列相同。30→60 的前六个帧号是 `0,2,2,4,4,6`，最后的 118 出现在解码索引 117–119，从 0 起算、两端都算。该位置与 [同源 Blender 对照](blender-vse-fps.md) 一致，与另外独立的 FFmpeg 对照不同。没有单独改变链路中的末帧策略，不能把三次出现归因于某个机制，也不能据此判断画质、插值优劣或给编辑器排名。

## 从仓库重新导出四份

从仓库根目录运行，不需要手动做工程、下载上次的视频或下载 KDE 的模板。需要 Linux、可从 PATH 执行的 Kdenlive（含 MLT 和 libx264）、Python 3.12、NumPy、FFmpeg 和 ffprobe。脚本使用隔离的 Qt offscreen 配置，不读取你的项目或预设：

```bash
python docs/experiments/kdenlive_fps_timing.py --out-dir kdenlive-fps-run
```

请用一个尚不存在的目录。脚本创建原生 `.kdenlive` 工程和 320×180 合成素材，Kdenlive 自己导出两路默认 MP4-H264/AAC 和两路仅视频 H.264；本地输出含每路 MP4、渲染日志，以及带版本、输入和输出摘要的 `measurements.json`。记录的重点是视频流时长、容器时长、音轨与帧号；脚本不提交或上传这些文件。退出 0 表示四路读数均吻合预期，1 表示已测到不同读数（留 JSON 供排查），2 表示缺工具、输出目录已存在或流程没跑完。中途失败保留本地诊断文件，请换用新的输出目录重试。

**已复核环境：** Debian 13 / x86-64、Kdenlive 24.12.3、独立 FFmpeg/ffprobe 7.1.6。该环境的两份输入和四份导出与下面原始实验公布的 MP4 摘要逐字节一致；版本预检只确认程序身份，并不锁定构建；不同系统、版本或构建不承诺相同文件字节。本脚本仅测试这套后台流程，不是 GUI 或剪映实测。没有 Kdenlive 时可直接浏览下方归档读数，也可运行 `python tools/fps_demo.py` 本地观察相同的帧率概念；后者是独立 FFmpeg 合成对照，不能复现 Kdenlive 的 AAC 容器结果，也不认证旧媒体。

## 本次复跑设置

- **平台：** Debian 13.7 / x86-64，Kdenlive 24.12.3，独立验证用 FFmpeg/ffprobe 7.1.6。隔离用户配置，使用 Qt offscreen 运行；只证明这套后端流程复跑成功，未验证其他系统或 GUI。
- **输入：** 用 [Blender 对照里的同一生成方法](blender-vse-fps.md#从仓库复跑)制作 `native-60.mp4` 和 `source-30.mp4`。先按 JSON 的 `input_mp4_sha256` 核对文件，确认是同一批素材。
- **工程：** 从 [KDE 的固定版本测试工程](https://github.com/KDE/kdenlive-test-suite/blob/7f8f1504efd7ff9f870c8fa3a79b5f8b2fb6b072/projects/avfilter-avgblur.kdenlive)派生，改用合成输入，去掉原效果。两份各一条视频素材，不加转场、代理、倍速或音频输入。项目是 320×180、60 fps、逐行、方形像素、16:9、Rec.709，时间线为帧 0–119（含两端），使用的素材链保留 `eof=pause`。存为两份原生 `.kdenlive` 工程。**原始工程没有入库；上面的复跑脚本会独立生成同规格工程。**
- **预设：** 默认行采用 24.12.3 的内置 MP4-H264/AAC，不传 `--render-preset`。仅视频行用自定义 MP4 预设 `RenderTruth H264 video only`；参数是 `f=mp4 movflags=+faststart vcodec=libx264 crf=%quality preset=veryfast pix_fmt=yuv420p g=15 an=1 audio_off=1`，默认质量 23。

在已准备好以上工程与预设的 Linux 工作目录中，依次使用不会覆盖旧证据的输出名。将环境变量 `RENDERTRUTH` 指向 RenderTruth 检出目录的绝对路径。以下命令不负责重建工程或安装 Kdenlive：

```bash
kdenlive --render native-60.kdenlive native-60-default.mp4
kdenlive --render source-30.kdenlive source-30-default.mp4
kdenlive --render-preset "RenderTruth H264 video only" --render native-60.kdenlive native-60-video-only.mp4
kdenlive --render-preset "RenderTruth H264 video only" --render source-30.kdenlive source-30-video-only.mp4

# 对每个输出复核，下面以 30 fps 输入的默认预设为例。
ffprobe -v error -count_frames -show_streams -show_format -of json source-30-default.mp4
python "$RENDERTRUTH/tools/analyze.py" fps source-30-default.mp4
```

第二次在隔离目录重新导出四份，均逐字节匹配第一次保存的文件；另外重新解码，确认每份复跑导出的帧号与灰度帧摘要，都与第一次的对应文件相同。手上有文件时，可用 `sha256sum` 核对 JSON 的 `input_mp4_sha256`、`replay_output_mp4_sha256`；`archived_measurement_json_sha256` 只对应归档的**原始测量记录**，不是公开摘录的摘要。仅凭摘录不能核验一份未持有的媒体。此观察不计入报告站的 26 条历史演示。
