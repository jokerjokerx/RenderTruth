# 如何驱动各编辑器导出

本目录只记录**怎么把测试素材按固定参数导出**。目标不是评测软件本身，而是让「同素材 → 同设置 → 导出文件」这一步可复现、可归档。

## 自动化程度一览

| 软件 | 自动化路径 | 备注 |
|---|---|---|
| DaVinci Resolve | **官方脚本 API**（Python/Lua）+ 工程模板所示：`StartRendering`；CLI 入口 `resolve`/外部脚本 | 最成熟的自动化；Windows 上可用 `.setting` 模板 + 脚本渲染 |
| Adobe Premiere Pro | ExtendScript/UXP：`app.project.exportAsMediaDirect(output, preset.epr, workArea)`；或交给 **Media Encoder watch folder** | 需要 `.epr` 预设文件；UI 弹窗需在设置里关闭 |
| Adobe Media Encoder | 支持 watch folder 监控 + 预设，适合无人值守 | 与 Premiere 共用预设 |
| Final Cut Pro | macOS 专用；FCPXML 工程 + AppleScript/`osascript` 自动化；或导出 XML 交给 Compressor | Windows 环境不可用 |
| 剪映 / CapCut | **无公开 CLI/脚本**；只能半自动：固定操作步骤 + 屏幕录制/截图记录，或 Windows UI Automation（pywinauto/OCR） | 版本更新频繁，脚本易碎；MVP 阶段推荐半自动 + 手工记参数 |
| HandBrake / Shutter Encoder | `HandBrakeCLI` / 命令行 | 作为编码参考链路（oracle） |
| ffmpeg | 直接命令行 | 参考基线 |

## 剪映 / CapCut 半自动记录模板

导出时同时记以下字段（与 `record.py` 的 `--params` 对应）：

```
app=CapCut  version=6.x  os=Windows 11  gpu=RTX 4060
素材=assets wastes/pseudo4k/source_4k.mp4 (sha256 ...)
导出: 分辨率 3840x2160 | fps 30 | 编码 H.265 | 码率 100 | 色彩 Rec.709 | 硬件加速 关
备注: 项目设置与导出设置一致；无喜爱的滤镜=无
```

## 参数固定原则

- 一个实验一次只变一个变量（例如只变分辨率，锁定 fps/编码器/码率）。
- 记录：软件版本、OS、GPU 型号与驱动版本、编码器选择（硬/软）、码率、色彩空间、HDR 开关。
- 同一配置至少重复 3 次看波动（编码器行为可能随负载/GPU 变化）。
- 导出文件保留原始字节 + sha256；不要只留转码后的样本。
