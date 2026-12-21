# RenderTruth：视频导出检测 / Video Export Benchmark

用可复现的测试素材检查视频导出：使用帧号对照检测重复帧、测量有效帧率，并分析伪 4K（低分辨率放大）、HDR 和色偏。

Reproducible video export verification: detect repeated frames and measure effective FPS using the project’s marked test footage, and check for upscaled 4K, HDR metadata and clipping, and color shifts.

> **当前结果范围：** 仓库中的 Demo 均由 FFmpeg 模拟，用于验证检测方法，不是剪映（CapCut）、Premiere Pro 或达芬奇（DaVinci Resolve）的实测结果。
> 另见 [Blender 4.3.2 视频序列编辑器的后台导出对照](docs/experiments/blender-vse-fps.md)：两段合成输入经实际编辑器导出，不是剪映实测，也没有混入 Demo 数据。

**视频编辑器渲染真实性实验室。** 研究对象不是软件宣传的参数，而是导出文件的像素（和样本）里实际发生了什么。

> 目前针对视频编辑器的评测大多停在"软件对比"或"看着还行"；RenderTruth 只做一件事：用**确定性测试素材**量化软件「声称的导出参数」与「实际输出表现」的差距，并把每条实测写成可复现的 JSON 记录，长期积累成可被引用的公开数据库。

## 一条命令看懂重复帧

只想看结果，不用安装：[打开在线报告](https://jokerjokerx.github.io/RenderTruth/) · [直接看帧率对照](https://jokerjokerx.github.io/RenderTruth/experiment-fps.html)。

**用对素材再测：** `analyze.py fps` 的有效帧率、帧号重复率和重复位置，都依赖本仓库测试素材上的帧号方块。不要用它们判断普通口播或其他未标记视频有没有丢帧或补帧。 还没安装媒体依赖时也可以先运行 `python tools/analyze.py --help` 查看支持的命令。先用下面的 [`fps_demo.py`](tools/fps_demo.py) 生成对照；判据与限制见[帧率实验说明](specs/02-fps.md)。

要自己复跑：在仓库根目录运行。需要 Python 和带 libx264 的 FFmpeg/ffprobe；若当前 Python 环境还没装 NumPy，先执行 `python -m pip install numpy`。

```console
python tools/fps_demo.py
```

两个 2 秒的合成片段都标称 **60 fps**。原生对照的 120 帧各不相同，有效帧率 **60 fps**、重复率 **0%**；另一个先降为 30 fps 再补回 60，有效帧率 **30 fps**，119 对相邻帧中有 60 对重复（**50.42%**）。命令会解码两份视频并核对这些结果。这不是剪映、Premiere 或达芬奇的实测。

无需下载素材，也不用生成全套实验。默认运行后清理片段；要保留两份 MP4，可加 `--out-dir fps-demo`（须为尚不存在的目录）。两段编码及核对成功后才创建该目录；若在编码或核对阶段失败，修好后可用原路径重试。 在 Linux/macOS 用 `--out-dir` 时，目标文件系统需支持硬链接；Windows 使用不覆盖已有文件的重命名。

## 为什么值得做

- 同类信息散落在论坛争论、单个编码对比、单次口头评测里，没有统一素材、统一指标、长期回归。
- 已存在可复用的零件，但还没被拼成「跨软件 × 参数真实性 × 版本回归」的结果库：
  - [video-encoding-comparison](https://github.com/germain-italic/video-encoding-comparison)：多相机/编码逐帧打分 + HTML 报告
  - [Cuena/4k-vsr-detection](https://github.com/Cuena/4k-vsr-detection)：4K 放大/超分检测模型
  - [REAL VERSUS FAKE 4K 数据集 (Zenodo)](https://zenodo.org/records/4526657)：真假 4K 图像数据集
  - [ITU-R BT.2111-3](https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.2111-3-202505-I!!PDF-E.pdf)：HDR 测试彩条参考标准
  - [WPO visualmetrics](https://chromium.googlesource.com/external/github.com/WPO-Foundation/visualmetrics/)：重复帧剔除工具
  - [storytold/filmcraft codec parity](https://raw.githubusercontent.com/storytold/filmcraft/master/docs/codec-parity.md)：Premiere 编解码一致性测试方法
- 本仓库的差异化：「跨软件、可公开、可复现、按版本累积」的实测报告库，而不是又一个编码器 benchmark。

## 9 项实验 · 全部可跑

**当前 demo 记录全部由 ffmpeg 模拟"真导出/假导出"生成，用于校准判据与翻转；真实编辑器（剪映 / Premiere / 达芬奇）的实测记录是 Roadmap 第一项。**

| # | 实验 | 测什么 | 实测读数（demo） | 入口 |
|---|---|---|---|---|
| 1 | 伪 4K | 是否保留 >1080p Nyquist 的原始高频细节 | 真导出 `hi_deficit 0.0 dB`（false）；1080p→4K 上采样 `−15.17 dB`（true） | `analyze.py pseudo4k F --ref R` · [01](specs/01-pseudo-4k.md) |
| 2 | 帧率 60fps | 是否靠重复帧凑帧率 | 合成对照：真 60fps 重复 `0/119`、有效 `60fps`；30fps 补 60 重复 `60/119`、有效 `30fps`（存档报告为旧口径，见规格） | `analyze.py fps F` · [02](specs/02-fps.md) |
| 3 | 色彩偏移 | 导出前后 ΔE2000、范围/原色 | 真 `0.0`；gamma 偏移 `3.408`（max `5.148`） | `analyze.py color F --ref R` · [03](specs/03-color.md) |
| 4 | HDR | 位深/传递/原色/矩阵、ST2086、MaxCLL、高光裁切 | 真 0 条；SDR 8-bit 直切 10 条；仅去元数据 2 条；错标签 8 条 | `analyze_hdr.py F --ref R` · [04](specs/04-hdr.md) |
| 5 | 音频 | 重采样/高频滚降/削波/声道交换 | 真 0 条；重采样 `hf −15.5 dB, bw −1453 Hz`；削波 `clip_ratio 0.184`；swap `cross 1.0` | `analyze_audio.py F --ref R` · [05](specs/05-audio.md) |
| 6 | 多次编辑导出 | N 次重编码的画质漂移、码率膨胀 | 单代 `PSNR-Y 43.65`；10 代 crf20 `−0.90 dB / VMAF −0.83`；crf30 `VMAF −2.81, 码率 ×2.09` | `exp_multigen.py` · [06](specs/06-multigen.md) |
| 7 | 硬件编码 | NVENC vs 软件编码（同目标码率） | x264 `3.804 Mbps / VMAF 97.19 / 34.85 dB`；nvenc-H.264 `6.176 / 99.02 / 35.35`（码率不等，见 spec） | `exp_hwenc.py` · [07](specs/07-hwenc.md) |
| 8 | 字幕渲染 | 时间轴、位置、透明度、字体回退、整段缺失 | clean `all_clear`；时间 `+400 ms`、位置 `dx −505 / dy −160`、alpha `ratio 0.478`、字体缺失回退 Arial（SHA 相等）；缺 cue/无字幕轨 `missing_cue`（coverage 0.5 / 0.0） | `analyze_subs.py` · [08](specs/08-subtitles.md) |
| 9 | 版本回归 | 同一素材新旧版本记录 diff | 3 组夹具：信号翻转 `exit 1`；小漂移 `exit 0`；未配对 `exit 0` 不误报 | `regress.py` · [09](specs/09-version-regression.md) |

### 复核一条已有记录

将记录和实际使用的两份素材（原输入、导出）放到本机：

```console
python tools/replay.py run.json --input "inputs/source.mp4" --export "exports/result.mp4"
```

素材搬过目录也可以：只读取命令里指定的文件，不根据 JSON 中的旧路径找素材。若记录另有独立参考，用 `--ref` 指向本机原件。只有 SHA-256 一致且原记录的数值和布尔指标均得到覆盖、读数相符，才返回 0。不同文件或缺测不是通过。命令只向终端输出 JSON，不创建素材，也不修改旧记录。[退出码与比较边界](docs/verify.md#复核单条记录)。

## 端到端验证与报告站

```powershell
python tools/verify_all.py        # 全量核验，终端打印本次报告路径和实际 PASS / FAIL / SKIP
python tools/verify_all.py --fast # 开发期快速检查
python tools/build_site.py        # -> site/（当前 26 条记录、8 个实验、19 个软件名）
```

- `verify_all.py`：素材预检、schema/sha256、signals 布尔性、文件名极性一致性、analyzer 重算一致（`abs ≤ max(0.05, 2%)`）、自发现 `analyze_*.py`。新报告写入 `verification-reports/verify-*.json`（终端打印本次完整路径），不会覆盖已归档的 `results/demo/verify_report.json`；新增实验只需按约定添 `analyze_<exp>.py` 即被自动发现（硬断言模板见 [docs/verify.md](docs/verify.md)）。重算覆盖有独立 analyzer 的实验（pseudo4k/fps/color/hdr/audio/subs）；`hwenc`/`multigen` 目前仅做 schema 校验，其对比指标由 `exp_*.py` 自行复算。
- 如何读完整验证：看 `Historical replay` 行。只有输入、导出和所用参考的字节摘要一致，且可比指标通过，才算历史复核成功。重新生成的同名素材单列为本地对照，差异不会消失，也不代表历史回归；要让这些本地漂移也阻断 CI，加 `--fail-on-local-drift`。缺文件或没算出来不算通过。总断言数与复核的记录数不是一回事。
- `build_site.py`：把 `results/**/*.json` 的记录生成**完全离线**的静态报告站（`file://` 可开），含按实验/软件/版本/信号筛选、搜索、排序、行内展开完整 metrics JSON；`node --check site/app.js` 与 `node --check site/data.js` 通过。用法与发布见 [docs/report-site.md](docs/report-site.md)。

## 目录

```
RenderTruth/
  README.md
  specs/                  # 每项实验的定义、素材、指标、阈值、踩坑
    01-pseudo-4k.md  02-fps.md  03-color.md  04-hdr.md  05-audio.md
    06-multigen.md   07-hwenc.md  08-subtitles.md  09-version-regression.md
  tools/
    rtcommon.py         # 公共路径、ffprobe、色块布局、ffmpeg 调用
    plugins.py          # gen_/analyze_/exp_ 的文件名约定与动态发现
    gen_assets.py       # 内置三项素材（all 时串联 gen_hdr/gen_audio/gen_subs）
    analyze.py          # pseudo4k / fps / color 分析器（CLI + 函数）
    record.py           # 一次实测 -> results/<exp>/*.json（schema=1）
    gen_hdr.py  analyze_hdr.py
    gen_audio.py analyze_audio.py
    exp_multigen.py     # 多次重编码链
    exp_hwenc.py        # 硬件编码对比
    gen_subs.py analyze_subs.py
    regress.py          # 新旧版本记录 diff（exit 0/1/2/3）
    verify_all.py       # 端到端验证
    build_site.py       # 静态报告站
  assets/                 # 生成素材（体积大，.gitignore 排除；脚本可重建）
  results/demo/           # 实测记录（*_true / *_fake / *_shift 等 + 报告 JSON）
  site/                   # 报告站产物（index.html + data.js + 各实验页）
  docs/                   # verify.md、report-site.md、regression-demo/
  adapters/               # 各编辑器驱动说明、自动化配方
```

## 快速开始

```powershell
cd RenderTruth
python tools/gen_assets.py all        # 需要 ffmpeg/ffprobe、numpy；subs 还需字体；会同时重建内置三项的 demo 导出夹具
python tools/analyze.py fps assets/fps/source_60fps.mp4
python tools/verify_all.py
python tools/build_site.py
```

记录自己实际导出的文件（以下仅为命令示例，软件版本、参数和文件名应换成本次真实值）：

```powershell
python tools/record.py --experiment color --app "CapCut" --version "6.0" `
  --params "4K / 60fps / 100Mbps / H.265" --input assets/color/source_bars.mp4 `
  --export D:/exports/capcut_bars.mp4 --ref assets/color/source_bars.mp4 `
  --notes "项目色彩空间 Rec.709，导出 H.265"
```

生成的记录：`schema=1`、`id`、`captured_at`、`experiment`、`app{name,version,export_params}`、`machine`、`input{file,sha256}`、`ref`/`ref_sha256`、`export{file,sha256,probe}`、`metrics`、`notes`。
每次采集都有独立 `id`，同一秒并行记录也不会共用默认文件名。软件名在文件名中会缩短并替换特殊字符，JSON 里的 `app.name` 保留原文。`captured_at` 保留到微秒；如果手动指定 `--out`，仍须使用尚不存在的文件。旧记录无需修改。

跨版本复测时，给同一条记录命令加 `--expect-input-sha256 <上次记录的 input.sha256>`。例如 PowerShell 可用 `$sha = (Get-Content -Raw .\baseline.json | ConvertFrom-Json).input.sha256`，再传 `--expect-input-sha256 $sha`。工具在分析前和写记录前各读一次源素材；摘要不符或文件在采集中发生变化，退出 2，不写记录。输出路径从旧版的同名覆盖改为只新建：批处理请为每次采集使用不同的文件名，不会覆盖已有记录或媒体。

只比较**源文件的字节**：不要填 `export.sha256`，也不要把哈希吻合当作导出自某个编辑器的证明。请另行保留应用版本、真实导出设置与导出原件；重新生成的合成素材字节也可能随编码环境而不同。

### 记录约定

- `--ref` 只用于接受参考文件的分析器；例如 FPS 从导出内的帧号方块测量，不接受 `--ref`。不支持的显式参考会报错，不写记录。无法取样的色卡（例如尺寸过小）或出现 NaN / 无穷值的测量会说明问题，不生成看似通过的记录。
- `metrics.signals` **只能放 bool**；辅助列表（如字幕的 `issues`）放 `metrics.issues`。
- `verify_all.py` 的 reference 解析优先级：记录顶层 `ref` → `metrics.reference`（path/video/file）→ `input.file`。
- 信号极性按实验解释：字幕的 `all_clear` 与硬编的 `actual_bitrate_within_10pct` / `vmaf_ge_90` / `psnr_avg_ge_35db` 为“好 = true”；其他实验不能仅凭同名字段改变方向。参考使用只作说明，无有效 VMAF 读数不判定。
- 新增实验：`tools/gen_<exp>.py`（素材）、`tools/analyze_<exp>.py`（`analyze_<exp>(path, ref=None)` -> dict，含 `signals`/`probe`）、可选 `tools/exp_<exp>.py`（自定义驱动）；`record.py`、`verify_all.py`、`build_site.py` 自动发现。
- 版本对比：`python tools/regress.py --old results/v1 --new results/v2 --out regression.json`；旧版/新版记录必须同 `input.sha256` 且 `export` basename 稳定（exit 1=回归，2=输入/配置错误）。CI 可加 `--min-pairs 1`：没有任何记录配对时返回 3（证据不足），不再把“没比上”当成通过；可把 1 调成预期的最少组数。

## 判定原则

- **不拿 ffprobe 的标称当结论**：实验测的是解码后的像素/样本行为。
- **所有判定相对参考**：同一素材的参考编码或对照链路作为基线；阈值先在 baseline 上校准。
- **一次导出一条记录**：素材、导出、软件版本、机器信息全部入档，否则半年后不可复现。
- **正负例成对存在**：每项实验都有 `*_true` 与 `*_fake`/`*_shift`，判据必须在两者间翻转。

## 已知局限（读结果前先看）

- 当前 demo 是 **ffmpeg 模拟导出**，不是剪映/Premiere/达芬奇的实测；它们只证明判据能翻转，不代表任何实际软件的结论。
- HDR：x265/ffmpeg 在本机把 ST2086/MaxCLL 夹到 1000 nits，>1000 nits 元数据须另用支持的工具验证；素材逐帧相同，P 帧偏乐观。
- 硬编：libx264 实际只到 3.804 Mbps（目标 6M 的 63%），nvenc-H.264 6.176 Mbps；**码率不等，不能直接当"NVENC 效率更高"**；80 帧短片，耗时不外推长片。
- 多次导出：crf20 下 VMAF/码率信号未达阈值（不是"无退化"）；crf30 才翻转；banding 只是低置信度代理。
- 字幕：`font_fallback` 实为"渲染字形与名义字体不同"，显式 Arial 也会命中；`missing_cue` 只在有期望 cue 却检不到时触发（coverage<1.0）；阈值校准于 1280×720；`subs_true` 是与参考同文件的零差异自检，真正阴性由各 fake 配置与 harness 自造样例证明；clean 基准依赖本机 `msyh.ttc`/`arial.ttf`。
- 音频：有损编码低通可能误报高频判据（低码率需同 codec 对照）；AAC 256k/48k 实测未触发。
- 所有 demo 报告由 ffmpeg 模拟链路生成，`assets/` 不入库（`.gitignore`），可用 `python tools/gen_assets.py all` 重建。记录中的输入/导出路径在公开版本中已改写为仓库相对路径。

## Roadmap（按价值排序）

1. **真实编辑器实测**：把 `adapters/` 里的自动化配方变成实际记录——Resolve 脚本渲染队列、Premiere ExtendScript + AME watch folder、剪映/CapCut 半自动固定步骤；先跑九项实验的 `true/fake` 对照，再贡献公开结果库。
2. **验证与发布**：[GitHub Pages 报告站](https://jokerjokerx.github.io/RenderTruth/) 已上线。后续在 CI 增加完整素材的端到端验证，并整理阈值模板。
3. **版本回归**：同一软件多个版本用同一批素材重跑，`regress.py` 出 diff。
4. **素材扩充**：运动素材、自然影像、低照度/噪声、HDR 长片、VFR 时间线。
5. **测试台自动化**：批量录制 + 环境信息自动采集 + 版本捕获。
6. 细分专题：4K/HDR 超 1000 nits 元数据、HDR10 元数据仅丢失但像素仍 HDR 的单独分类、长片导出、字幕字体枚举。

## 许可证

MIT — 见 [LICENSE](LICENSE)。实测数据（`results/`）与报告站（`site/`）随仓库以同一许可证发布；引用时请注明实验版本、记录 id 与导出环境。
