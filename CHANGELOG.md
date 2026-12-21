# 变更记录

## 0.1.0 · 2026-12-21

首个源码版本。下载并解压完整源码，在根目录运行 `python tools/analyze.py --help`；不用 Python 也可以直接打开 `site/index.html` 看报告。完成实际分析需要相应的媒体依赖，见 [README](README.md)。

范围：26 条 FFmpeg 合成演示与单列的 Blender / Kdenlive 后台导出实验分开呈现；不是剪映的界面导出实测。

### 单条记录复核

- 新增 `tools/replay.py`，用当前分析器复核一份既有记录。明确传入本地素材和导出（必要时传原参考）；原件摘要、数值和布尔字段均通过才返回 0。不同字节和缺测不再混同为通过；原 JSON 和素材都不改写。

### 版本回归与 CI

- `analyze.py --help` 和参数错误提示在未安装媒体依赖时也能显示。实际分析的依赖和输出不变。
- 两份记录的素材同名、但已知输入摘要不一致时，列为未配对，不再据此判回归。缺失摘要的旧记录仍可按名称回退配对。可给 `tools/regress.py` 加 `--min-pairs N` 要求至少 N 组可比素材：**0** 无回归且满足门槛，**1** 已检出回归（优先），**2** 输入或参数错误，**3** 证据不足。默认不设门槛；退出 0 不等于有可比样本。（[#1](https://github.com/jokerjokerx/RenderTruth/pull/1)、[#4](https://github.com/jokerjokerx/RenderTruth/pull/4)）
- `--out` 不能与输入记录或阈值重合；如果按目录扫描输入，JSON 报告须另存到输入树之外。新报告写完整后才替换旧报告，写入失败返回 2。（[#6](https://github.com/jokerjokerx/RenderTruth/pull/6)）
- 独立于 Pages 发布的 Python 检查现在会用 FFmpeg、ffprobe、libx264、NumPy 和 SciPy 实跑合成视频与音频；缺依赖或出现跳过都不能让 CI 通过。本地只看帧率不需 SciPy，音频分析缺它时会在解码前给出安装提示。（[#2](https://github.com/jokerjokerx/RenderTruth/pull/2)、[#14](https://github.com/jokerjokerx/RenderTruth/pull/14)、[#16](https://github.com/jokerjokerx/RenderTruth/pull/16)）

### 帧率实验

- 新增可离线运行的 Kdenlive 实验脚本：自动创建两份原生工程，以默认含 AAC 和仅视频预设各导出两路，保留本地日志与测量。已复核的 24.12.3 环境四份导出与原报告摘要完全相同；旧报告与媒体不改写。
- 报告首页和 FPS 页会在收录旧版合成对照时说明：59.5 / 29.5 fps 是存档，当前演示可复跑得到 60 / 30 fps。两组都不是剪映实测。说明不依赖 JavaScript，也不改写测量记录。
- 安装带 libx264 的 FFmpeg、ffprobe 和 NumPy 后，直接运行 `python tools/fps_demo.py`，即可离线生成并分析两秒的原生 60fps 与 30→60fps 对照；也可以不安装任何工具，直接看 [帧率报告](https://jokerjokerx.github.io/RenderTruth/experiment-fps.html)。（[#9](https://github.com/jokerjokerx/RenderTruth/pull/9)、[#13](https://github.com/jokerjokerx/RenderTruth/pull/13)）
- N 帧只有 N−1 对相邻帧，首帧不可能重复上一帧。两秒合成对照：原生 60fps 的重复率为 0/119，30fps 补为 60fps 的为 60/119；归档的旧口径测量值未改写。（[#3](https://github.com/jokerjokerx/RenderTruth/pull/3)）
- FPS 分析新增 `repeat_token_runs`，给出可读帧编号连续重复的位置（解码帧从 0 开始，含两端）及重复帧对数。仅位置移动不会触发数值回归，重复率变化仍会参与比较。该结果用于带编号的测试素材，不是对任意静止画面的“假帧”判定。（[#5](https://github.com/jokerjokerx/RenderTruth/pull/5)）

- 有效标记帧率优先用视频流时长，不把尾部音频计进去；`fps_timing` 明示使用的视频流、容器退回或未知状态。README 在入口说明：只用带本项目帧号的素材，不拿普通口播判重帧或真假。（[#23](https://github.com/jokerjokerx/RenderTruth/pull/23)、[#25](https://github.com/jokerjokerx/RenderTruth/pull/25)）

- [Kdenlive 后台导出观察](docs/experiments/kdenlive-fps-timing.md) 用两种音轨预设独立复跑同一批合成帧号素材：视频流均为 2.000 秒，带静音 AAC 的容器为 2.005 秒；公开测量摘录，不提供工程或媒体，不计入历史演示。

- `fps_demo.py --out-dir` 在暂存区完成两段编码与帧号核验后才创建目标。编码或核验失败可用原路径重试；不覆盖既有文件。Linux/macOS 在不支持硬链接的文件系统上会给出换目录提示。（[#30](https://github.com/jokerjokerx/RenderTruth/pull/30)）

### 采集与复核

- `record.py --expect-input-sha256` 可按上一次的输入摘要确认素材。每次采集生成独立编号，同一时刻可保存多条；默认文件名保留可读中文，JSON 里的软件名不改。`--out` 拒绝覆盖已有文件。[实测投稿表单](https://github.com/jokerjokerx/RenderTruth/issues/new?template=editor-measurement.yml) 列出软件版本、实际设置、读数和复现步骤。（[#12](https://github.com/jokerjokerx/RenderTruth/pull/12)、[#15](https://github.com/jokerjokerx/RenderTruth/pull/15)、[#18](https://github.com/jokerjokerx/RenderTruth/pull/18)）
- `verify_all.py` 每次把新报告写入 `verification-reports/`，不再覆盖 `results/demo/verify_report.json`。原先读取固定归档路径的脚本请改用本次打印的路径。（[#13](https://github.com/jokerjokerx/RenderTruth/pull/13)）
- 历史复核先确认输入、导出、参考的原始字节，再比较可比指标。原字节的指标漂移始终退出 1；本地重建素材的漂移默认单列，`--fail-on-local-drift` 可让它阻断，退出 0 并不代表已复现历史。一次 Linux / FFmpeg 7.1.6 重建中，原字节可核实 **0/26**；本地 15 条指标相符、5 条漂移、6 条未比较。（[#17](https://github.com/jokerjokerx/RenderTruth/pull/17)）

- `verify_all.py --fast` 只安全补缺失的四项核心输入，不重编码已有源、不生成音频/HDR/字幕或演示导出；依赖没齐先停止。默认全量验证仍能重建完整合成夹具。同一云机的一次复跑（已有 FPS 源、缺其余三项）：素材文件从 39 个降到 4 个，耗时从 122 秒到 54 秒。这是该夹具的读数，不是通用速度承诺。（[#26](https://github.com/jokerjokerx/RenderTruth/pull/26)）

- 分析、采集和历史复核不再忽略显式参考文件；不支持的 `--ref` 会报错，不保存记录。无有效色块或 NaN / 无穷值的测量也不能保存为有效结果；已有异常记录原件不改，报告只显示未判定及原因。（[#31](https://github.com/jokerjokerx/RenderTruth/pull/31)、[#32](https://github.com/jokerjokerx/RenderTruth/pull/32)）
- 复核、报告站和版本回归采用同一判断：只按所属实验解释通过型信号。无有效 VMAF 读数不当作异常或通过，字幕参考信息不参与质量判定。

### 离线报告站

- 索引页和各实验页会标出来源和记录数，关闭 JavaScript 时也能看到每行的演示标记。归入 demo 目录的记录是演示；其他目录不因此成为经过验证的编辑器实测。帧率页面区分编号重复与像素近似静止。现有站点由 26 条记录生成 8 个实验页及 1 个索引页，不改写原始 JSON。（[#7](https://github.com/jokerjokerx/RenderTruth/pull/7)）
- 通过型指标不再被误算为缺陷；未测得的 VMAF 显示未知。CI 会比对重建与仓库内待发布的页面、数据和清单，捕捉过期、缺失或多余的实验页。（[#10](https://github.com/jokerjokerx/RenderTruth/pull/10)、[#11](https://github.com/jokerjokerx/RenderTruth/pull/11)）

- 首页和帧率页单独链接 [Blender VSE 后台导出实验](docs/experiments/blender-vse-fps.md)，不开 JavaScript 也能访问；两段带帧号的合成输入经 Blender 4.3.2 本体导出，不计入原有 26 条 FFmpeg 示例。[JSON 摘录](docs/experiments/evidence/blender-vse-fps.json) 不用安装即可对照两份 Blender 读数和一份独立 FFmpeg 对照；不是原视频、原始记录或导出来源证明。（[#24](https://github.com/jokerjokerx/RenderTruth/pull/24)、[#27](https://github.com/jokerjokerx/RenderTruth/pull/27)）

**验证边界：** [#20](https://github.com/jokerjokerx/RenderTruth/pull/20) 修复帧率演示在重定向时打印中文路径的编码错误。[合并后的 Ubuntu 和 Windows 托管 CI](https://github.com/jokerjokerx/RenderTruth/actions/runs/50463780943) 各 74 项通过、零跳过；原有三组版本回归夹具的退出码仍为 `1 / 0 / 0`。CI 和报告站的演示对照来自 FFmpeg；单列的 Blender 实验不代表剪映、Premiere Pro 或 DaVinci Resolve 实测。
