# 编辑器自动 / 半自动导出食谱（Resolve · Premiere · AME · FCP · 剪映）

> **实测状态先说清楚**
>
> - ✅ **已实测：ffmpeg 模拟管线**。`python tools\verify_all.py` 从素材重新编码真/假导出并断言判据，
>   2026-12-16 在本机 PowerShell 跑通（见 [docs/verify.md](../docs/verify.md)）。
> - ⚠️ **未在本机实测（本机没有对应软件）**：下面第 2–6 节的 Resolve / Premiere / Media Encoder /
>   FCP / 剪映 CapCut 食谱、脚本与命令都是可复制的模板，**尚未在真实软件里跑过**。菜单名、API 方法与
>   参数会随版本变化：以你机器上的版本为准，失败时先核对下面的「版本差异」备注。
>   这些食谱产出的是**被分析的导出文件**，不是“验证已通过”。

## 1. 通用约定（所有编辑器一致）

一次实验只变一个变量。软件版本、OS、GPU、编码器（硬/软）、码率/CRF、帧率、导出色彩标签都要写进
`record.py --params` 和 `--notes`。素材与 `--ref` 用仓库内路径，导出放到仓库外的固定目录。

| 实验 | 真导出（期望不触发） | 假导出（期望触发） | 分析命令 |
|---|---|---|---|
| pseudo4k | `source_4k.mp4` 进 3840×2160@30 项目，导出 4K（编码参数固定） | 按 spec 的可选基线把 `source_1080.mp4` 放大导出 4K；harness 用 `source_4k → 1080p → 4K` 做等价模拟 | `python tools\analyze.py pseudo4k EXPORT.mp4 --ref assets\pseudo4k\source_4k.mp4` |
| fps | `source_60fps.mp4` 进 60fps 时间线，导出 60fps | 60fps 源放进 30fps 时间线、输出 60fps（出现重复帧）；harness 用 `fps=30` 再 `-r 60` 模拟 | `python tools\analyze.py fps EXPORT.mp4` |
| color | `source_bars.mp4` 用同一导出设置、无色偏处理 | 相当于 `eq=gamma=1.08:brightness=0.02` 的调色/曲线/错误色彩管理；harness 用同名 ffmpeg 滤镜模拟 | `python tools\analyze.py color EXPORT.mp4 --ref assets\color\source_bars.mp4` |

导出后统一走：

```powershell
python tools\record.py --experiment pseudo4k --app "<APP>" --version "<VERSION>" `
  --params "<导出参数摘要>" --input "assets\pseudo4k\source_4k.mp4" `
  --export "C:\rt\exports\pseudo4k_true_<tag>.mp4" `
  --ref "assets\pseudo4k\source_4k.mp4" --notes "<真/假、步骤、机器>" `
  --machine "$env:COMPUTERNAME" --out "results\demo\pseudo4k_true_<tag>.json"

python tools\verify_all.py --fast   # schema + 命名一致性；全量还会重算 metrics
```

`record.py` 自动计算 input/export 的 SHA-256、运行 ffprobe 并写 schema=1 的记录。**文件名命名规则**
（`*_true*.json` 期望不触发、`*_fake*` / `*_shift*` 期望触发）见 docs/verify.md。

### 已实测的 ffmpeg 模拟管线（仅作对照）

下面命令与 `tools/verify_all.py` 一致，属于**已实测**路线；编辑器路线未实测。不要在报告里把两者混为一谈。

```powershell
# 真 4K：source_4k 原尺寸重编码
ffmpeg -y -loglevel error -i assets\pseudo4k\source_4k.mp4 `
  -c:v libx264 -preset fast -crf 12 -pix_fmt yuv420p `
  -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv `
  rt_pseudo4k_true.mp4

# 假 4K：先降到 1080p 再放大（模拟低分辨率管线）
ffmpeg -y -loglevel error -i assets\pseudo4k\source_4k.mp4 `
  -vf "scale=1920:1080:flags=area,scale=3840:2160:flags=bicubic" `
  -c:v libx264 -preset fast -crf 12 -pix_fmt yuv420p `
  -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv `
  rt_pseudo4k_fake.mp4

# 真 60fps / 假 60fps（30fps 内容重复）
ffmpeg -y -loglevel error -i assets\fps\source_60fps.mp4 -c:v libx264 -preset fast -crf 12 -pix_fmt yuv420p -r 60 rt_fps_true.mp4
ffmpeg -y -loglevel error -i assets\fps\source_60fps.mp4 -vf fps=30 -r 60 -c:v libx264 -preset fast -crf 12 -pix_fmt yuv420p rt_fps_fake.mp4

# 色彩偏移（gamma/brightness 假导出）
ffmpeg -y -loglevel error -i assets\color\source_bars.mp4 `
  -vf "eq=gamma=1.08:brightness=0.02" `
  -c:v libx264 -preset fast -crf 12 -pix_fmt yuv420p `
  -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv rt_color_fake.mp4
```

## 2. DaVinci Resolve（Python 脚本 API 渲染队列）

**未在本机实测（本机未安装 Resolve）。** Resolve 的外部脚本需要在系统设置里打开脚本服务、通过
Resolve 应用运行；Free 版本的外部脚本 API 受到限制（官方文档：外部脚本需要 Studio，19.1+ 起有变化）。
确认 `resolve` 正在运行且当前有项目。

环境变量（安装目录不同就改路径）：

```powershell
# Windows 默认路径；macOS/Linux 见 Resolve Developer/Scripting 目录
$env:RESOLVE_SCRIPT_API = "C:\ProgramData\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting"
$env:RESOLVE_SCRIPT_LIB = "C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll"
$env:PYTHONPATH = "$env:RESOLVE_SCRIPT_API\Modules;$env:PYTHONPATH"
# macOS: export RESOLVE_SCRIPT_API="/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
#        export RESOLVE_SCRIPT_LIB="/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
```

把下面脚本保存为仓库外文件，例如 `C:\rt\render_resolve.py`，修改顶部 `CONFIG` 后运行 `python C:\rt\render_resolve.py`：

```python
# Resolve 渲染队列模板（未实测）。外部脚本需要 Resolve Studio + 脚本环境变量，且 Resolve 正在运行。
import hashlib
import json
import os
import subprocess
import sys
import time
from fractions import Fraction

try:
    sys.path.append(os.path.join(os.environ.get("RESOLVE_SCRIPT_API", ""), "Modules"))
    import DaVinciResolveScript as dvr
except Exception as exc:
    raise SystemExit("无法 import DaVinciResolveScript：先设置 RESOLVE_SCRIPT_API/RESOLVE_SCRIPT_LIB/PYTHONPATH。" + str(exc))

CONFIG = {
    "media_dir": r"assets\pseudo4k",
    "clips": ["source_4k.mp4"],
    "timeline": "RT_pseudo4k_true",
    "out_dir": r"C:\rt\exports",
    "name": "RT_pseudo4k_true",       # 输出名（不带扩展名）
    "width": 3840, "height": 2160, "fps": 30,
    "format": "mp4",
    "codecs": ["H264", "H.264"],      # 不同版本的 H.264 名称；两个都试
}


def set_many(obj, mapping, label):
    bad = []
    for key, value in mapping.items():
        try:
            if not obj.SetSetting(key, str(value)):
                bad.append(key)
        except Exception as exc:      # 未支持的 key 因版本不同
            bad.append("%s(%s)" % (key, exc))
    if bad:
        print("WARN %s 未接受的设置: %s" % (label, bad), file=sys.stderr)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


resolve = dvr.scriptapp("Resolve")
if not resolve:
    raise SystemExit("连接 Resolve 失败：确认 Resolve 已启动、有打开的项目、外部脚本已启用")
project = resolve.GetProjectManager().GetCurrentProject()
if project is None:
    raise SystemExit("没有当前项目")
media = project.GetMediaPool()
os.makedirs(CONFIG["out_dir"], exist_ok=True)

# 1) 新建时间线前先尝试项目默认分辨率/帧率（只影响之后新建的 timeline）
set_many(project, {
    "timelineResolutionWidth": CONFIG["width"],
    "timelineResolutionHeight": CONFIG["height"],
    "timelineFrameRate": CONFIG["fps"],
}, "Project.SetSetting")

# 2) 导入素材并建时间线
paths = [os.path.join(CONFIG["media_dir"], c) for c in CONFIG["clips"]]
clips = media.ImportMedia(paths)
if not clips:
    raise SystemExit("ImportMedia 失败: %r" % (paths,))

timeline = None
if hasattr(media, "CreateEmptyTimeline"):
    timeline = media.CreateEmptyTimeline(CONFIG["timeline"])
    if timeline:
        set_many(timeline, {
            "timelineResolutionWidth": CONFIG["width"],
            "timelineResolutionHeight": CONFIG["height"],
            "timelineFrameRate": CONFIG["fps"],
        }, "Timeline.SetSetting")
        if not media.AppendToTimeline(clips):
            raise SystemExit("AppendToTimeline 失败")
if timeline is None:                  # 老版本/API 不可用时的回退
    timeline = media.CreateTimelineFromClips(CONFIG["timeline"], clips)
if not timeline:
    raise SystemExit("创建时间线失败")
set_many(timeline, {
    "timelineResolutionWidth": CONFIG["width"],
    "timelineResolutionHeight": CONFIG["height"],
    "timelineFrameRate": CONFIG["fps"],
}, "Timeline.SetSetting(post)")
if hasattr(project, "SetCurrentTimeline"):
    project.SetCurrentTimeline(timeline)

# 3) 容器/编码器（名称随版本变化；失败时请在 GUI 的 Deliver 页看当前名称）
fmt_ok = False
for codec in CONFIG["codecs"]:
    try:
        if project.SetCurrentRenderFormatAndCodec(CONFIG["format"], codec):
            fmt_ok = True
            break
    except Exception:
        pass
if not fmt_ok:
    raise SystemExit("SetCurrentRenderFormatAndCodec 失败；请先在 GUI 选 mp4 + H.264，再核对 API 名称")

# 4) 渲染队列：SelectAllFrames + 目标目录 + CustomName
settings = {
    "SelectAllFrames": True,
    "TargetDir": CONFIG["out_dir"],
    "CustomName": CONFIG["name"],
    "ExportVideo": True,
    "ExportAudio": False,
}
try:
    if not project.SetRenderSettings(settings):
        raise SystemExit("SetRenderSettings 返回 false（键可能被该版本拒绝）")
except Exception as exc:
    raise SystemExit("SetRenderSettings 失败: %s" % exc)

job_id = project.AddRenderJob()
if not job_id:
    raise SystemExit("AddRenderJob 失败（没有可渲染时间线/设置无效）")

started = False
try:
    started = project.StartRendering([job_id])   # 多数版本接受 job id 列表
except Exception:
    pass
if not started:
    try:
        started = project.StartRendering(job_id)
    except Exception as exc:
        raise SystemExit("StartRendering 失败: %s" % exc)
if not started:
    raise SystemExit("StartRendering 返回 false")

# 5) 轮询渲染状态（job id 用法随版本略有不同）
deadline = time.time() + 3600
while True:
    if time.time() > deadline:
        raise SystemExit("渲染超时")
    status_obj = project.GetRenderJobStatus(job_id) or {}
    status = status_obj.get("JobStatus")
    print("render status:", status, flush=True)
    if status == "Complete":
        break
    if status in ("Failed", "Cancelled"):
        raise SystemExit("渲染结束但失败: %r" % status_obj)
    time.sleep(2)

# 6) 找到导出、用 ffprobe 核对规格（导出设置没生效时这里会暴露）
out_path = os.path.join(CONFIG["out_dir"], CONFIG["name"] + ".mp4")
if not os.path.isfile(out_path):
    candidates = sorted(
        (p for p in (os.path.join(CONFIG["out_dir"], n) for n in os.listdir(CONFIG["out_dir"]))
         if p.lower().endswith(".mp4") and os.path.isfile(p)),
        key=os.path.getmtime, reverse=True)
    if not candidates:
        raise SystemExit("渲染完成但找不到 mp4 输出；检查 TargetDir/CustomName 与保存位置")
    out_path = candidates[0]

probe = subprocess.run(
    ["ffprobe", "-v", "error", "-select_streams", "v:0",
     "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,codec_name",
     "-of", "json", out_path],
    capture_output=True, text=True)
if probe.returncode != 0:
    raise SystemExit("ffprobe 失败: " + probe.stderr)
stream = json.loads(probe.stdout)["streams"][0]
fps_s = stream.get("avg_frame_rate") or stream.get("r_frame_rate")
fps_val = float(Fraction(fps_s)) if "/" in fps_s else float(fps_s)
print("OUTPUT:", out_path)
print("FFPROBE:", json.dumps(stream, ensure_ascii=False))
if (stream["width"] != CONFIG["width"] or stream["height"] != CONFIG["height"]
        or abs(fps_val - CONFIG["fps"]) > 0.01):
    raise SystemExit("输出规格与 CONFIG 不符：时间线/渲染设置未生效，别用它做真导出记录")
print("SHA256:", sha256_file(out_path))
```

导出后记录（把路径/版本换成实际值；`--out` 的文件名用 `*_true*` 或 `*_fake*` 便于 verify 命名检查）：

```powershell
python tools\record.py --experiment pseudo4k --app "DaVinci Resolve" --version "<Studio 版本>" `
  --params "mp4/H.264; 3840x2160@30; SelectAllFrames=true; ExportAudio=false" `
  --input "assets\pseudo4k\source_4k.mp4" --export "C:\rt\exports\RT_pseudo4k_true.mp4" `
  --ref "assets\pseudo4k\source_4k.mp4" --notes "Resolve 渲染队列脚本导出（未实测模板）" `
  --machine "$env:COMPUTERNAME" --out "results\demo\pseudo4k_true_resolve.json"
```

**版本差异提醒**：`CreateEmptyTimeline` / `SetCurrentTimeline` 在较新版本才稳定；
`SetRenderSettings` 若返回 false，把 `SelectAllFrames/MarkIn/MarkOut` 等键缩小到 GUI 能对应的最小集再试。
`VideoQuality` 的单位（码率或质量档）各版本不一致，所以模板没有设；请在 GUI 的 Deliver 页把码率/质量
固定好并在 `--params` 里写清楚；如果必须脚本设置，先查当前版本脚本 README 的键名再补。

## 3. Adobe Premiere Pro（ExtendScript `.jsx` + `.epr`）

**未在本机实测（本机未安装 Premiere）。** Premiere 的 `.epr` 是导出预设（导出/媒体页 H.264 等预设另存为）。
在 Premiere 里准备好序列（例如 3840×2160@30，60fps 实验则是 1280×720@60；源、序列、导出帧率
按实验表固定），再保存对应导出预设。ExtendScript 导出是阻塞调用，结束后才能读输出。

```javascript
// 未实测模板；保存为 C:\rt\export_premiere.jsx
// 用法：Premiere 中 File > Scripts > Run Script File...（菜单名/是否可用取决于版本；
// UXP 面板调用 .jsx 的方式不同，请按该版本官方文档）

#target premierepro

var CFG = {
    sequenceName: "RT_pseudo4k_true",
    presetPath: "C:/rt/presets/rt_4k30_h264.epr",
    outputPath: "C:/rt/exports/RT_pseudo4k_true.mp4",
    workAreaType: 0            // 19.2.8 文档：0=整条序列，1=入出点，2=工作区
};

(function () {
    var proj = app.project;
    if (!proj) { alert("没有打开的项目"); return; }

    var seq = null, i;
    for (i = 0; i < proj.sequences.numSequences; i++) {
        if (proj.sequences[i].name === CFG.sequenceName) { seq = proj.sequences[i]; break; }
    }
    if (!seq) { alert("找不到序列: " + CFG.sequenceName); return; }

    var preset = new File(CFG.presetPath);
    var output = new File(CFG.outputPath);
    if (!preset.exists) { alert("预设不存在: " + preset.fsName); return; }

    var ok = false;
    try {
        if (typeof proj.exportAsMediaDirect === "function") {
            ok = proj.exportAsMediaDirect(output.fsName, preset.fsName, CFG.workAreaType);
        } else {
            ok = seq.exportAsMediaDirect(output.fsName, preset.fsName, CFG.workAreaType);
        }
    } catch (e) {
        alert("导出异常: " + e.toString());
        return;
    }
    if (!ok) { alert("导出返回 false: " + output.fsName); }
    else { alert("导出完成: " + output.fsName); }
})();
```

- **预设怎么来**：Premiere 的 Export 页面设 H.264、Match Source，码率/质量/硬件编码固定，Preset 菜单
  Save Preset 存成 `.epr`。真假导出要固定同一个 `.epr`；fps 实验若要构造“30fps 序列输出 60fps”，
  另存一个 60fps 的 `.epr`（未经本机实测）。`exportAsMediaDirect` 在不同版本位置不同：
  社区示例用 `Project.exportAsMediaDirect(...)`，19.2.8 文档写的是
  `Sequence.exportAsMediaDirect(outputPath, presetPath, workAreaType)`，模板两种都探测。
- **跑法**：在 GUI 中依次打开 File > Scripts > Run Script File...（若菜单不可用，需要 CEP/UXP 扩展加载；
  没有像 ffmpeg 一样的官方无头命令行入口）。导出后按第 1 节用 `record.py` 记录，并更新
  `adapters/README.md` 提到的 `.epr` 预设。

## 4. Adobe Media Encoder（watch folder，半自动）

**未在本机实测。** AME 的 watch folder 是 GUI 功能：把素材丢进监视目录，AME 套用预设自动导出。
它适合“批量、少交互”，但放在队列前的项目设置/序列仍需在 Premiere 做好，且**没有稳定的命令行入口**。

1. 在 AME/Premiere 做好 H.264 预设（`.epr`），确认 H.264、分辨率、帧率、码率/质量、硬件编码与颜色标签；
2. 建两个目录：`C:\rt\ame\watch`（输入）与 `C:\rt\ame\out`（输出）；AME 里添加 watch folder，
   选择刚才的预设，输出到 `out`，保留原文件（不要把目录里的源删掉）；
3. 把待压素材复制进 watch 目录，等 AME 完成；
4. 下面的 PowerShell 模板轮询 `out` 目录，文件大小稳定后调用 `record.py`：

```powershell
# 未实测模板；在仓库根目录运行，例如：
# pwsh .\rt_ame_watch.ps1 -Watch "C:\rt\ame\out" -Experiment pseudo4k -InputFile "assets\pseudo4k\source_4k.mp4" -RefFile "assets\pseudo4k\source_4k.mp4" -Once
param(
    [Parameter(Mandatory=$true)][string]$Watch,
    [Parameter(Mandatory=$true)][string]$Experiment,
    [Parameter(Mandatory=$true)][string]$InputFile,
    [string]$RefFile = "",
    [string]$OutDir = "results\demo",
    [string]$App = "Adobe Media Encoder",
    [string]$Version = "25.x",
    [string]$Params = "H.264 Watch Folder preset; settings pinned in --notes",
    [string]$Notes = "",
    [switch]$Once
)
$ErrorActionPreference = "Stop"
$recorder = Join-Path (Get-Location) "tools\record.py"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$done = @{}
do {
    $files = @(Get-ChildItem -LiteralPath $Watch -Filter *.mp4 -File -ErrorAction SilentlyContinue)
    foreach ($f in $files) {
        if ($done.ContainsKey($f.FullName)) { continue }
        $len1 = $f.Length
        Start-Sleep -Milliseconds 1500
        $f.Refresh()
        if ($len1 -eq 0 -or $f.Length -ne $len1) { continue }   # 仍在写入或空文件
        $stem = [IO.Path]::GetFileNameWithoutExtension($f.Name)
        $outJson = Join-Path (Get-Location) ($OutDir + "\" + $stem + ".json")
        $argv = @($recorder, "--experiment", $Experiment, "--app", $App, "--version", $Version,
                  "--params", $Params, "--input", $InputFile, "--export", $f.FullName,
                  "--notes", $Notes, "--out", $outJson)
        if ($RefFile) { $argv += @("--ref", $RefFile) }
        if (Test-Path -LiteralPath $OutDir) {
            & python @argv
            if ($LASTEXITCODE -eq 0) { $done[$f.FullName] = $true; Write-Host "recorded $outJson" }
            else { Write-Warning "record.py 失败: $($f.FullName)" }
        }
    }
    if (-not $Once) { Start-Sleep -Seconds 3 }
} while (-not $Once)
```

- 输出文件名决定 verify 命名一致性（如 `fps_fake_watch.json` 含 `fake` → 期望触发；`fps_true_watch.json` → 不触发）。
  不想让文件名影响判据就取不含 true/fake 的名字，只做 schema 检查。
- `record.py` 自带 ffprobe；文件仍在拷入时它可能失败，模板会跳过该文件下轮再试。
- **无头/CI 限制**：AME 的监视目录不是稳定的 CLI 自动化接口；要在无人值守机器上全自动，需要 AME 的
  GUI 会话保持登录/启动，或者改用 ffmpeg / HandBrakeCLI 等真 CLI。不要把 GUI 自动点击当作已验证 API。

## 5. Final Cut Pro（macOS only，简要）

**未在本机实测（本机是 Windows，无法运行 FCP）。** FCP 没有官方命令行渲染入口；FCPXML 的时间线
生成与 FCP 版本强耦合，不能当作稳定 API。**保守做法**：用 FCP 的 Share 目标（Export File）手工导出，
目标预设固定（H.264、与源同尺寸/帧率、码率/质量固定），输出到 `~/rt/exports`，再跑记录：

```bash
# macOS，仓库根目录
python3 tools/record.py --experiment color --app "Final Cut Pro" --version "<版本>" \
  --params "Share destination: H.264; Match source; <码率>; <硬件/软件编码>" \
  --input "assets/color/source_bars.mp4" --export "$HOME/rt/exports/color_true_fcp.mp4" \
  --ref "assets/color/source_bars.mp4" --notes "FCP Share 手工导出（未实测）" \
  --out "results/demo/color_true_fcp.json"
python3 tools/analyze.py color "$HOME/rt/exports/color_true_fcp.mp4" --ref "assets/color/source_bars.mp4"
```

无人值守可在 macOS 上用文件夹监视器/启动脚本触发 record（未实测）。更稳的跨平台路线仍是
README 的 ffmpeg 路线或 Resolve / AME 路线；FCP 仅作为需要真实 FCP 导出时的手工食谱。

## 6. 剪映 / CapCut（半自动，无 CLI）

**未在本机实测。** 剪映专业版 / CapCut 桌面版**没有公开的稳定 CLI 或导出 API**；自动化导出只能靠
UI 自动化（pywinauto/OCR 等，极其脆弱，版本一更新就坏）或人工操作。**不要声称它有 CLI。**
诚实的做法是“固定步骤 + 可核对 SHA-256 + record.py”。

固定步骤（写入 `--notes` 或项目报告的 checklist）：

1. 固定并记录：剪映版本、Windows 版本、GPU、导出编码器（硬/软）、导出分辨率/帧率/码率/色彩标签；
2. 新建项目：项目分辨率/帧率与实验一致（pseudo4k=3840×2160@30；fps=1280×720 或更高 @60；
   color=1920×1080@30），色彩空间/范围按素材（bt709 limited）；
3. 导入素材，只保留一条完整片段，不加转场/特效/变速，不裁切（保持长度）；时间线帧率固定
   （fps 实验需要 60fps 时间线，导出也必须是 60fps；若该版本不能同时设“30fps 时间线、60fps 输出”，
   如实记录“无法构造”）；
4. Export 设置：H.264、与项目相同尺寸、码率/质量固定，记录硬件加速开关；导出到固定路径
   `C:\rt\exports\<experiment>_<true|fake>_capcut.mp4`；
5. 记录：用下面命令（`record.py` 自己算 SHA；另可用 Get-FileHash 核对导出的文件确实是你记录的那个）。

```powershell
Get-FileHash -LiteralPath "C:\rt\exports\pseudo4k_true_capcut.mp4" -Algorithm SHA256

python tools\record.py --experiment pseudo4k --app "剪映专业版" --version "<版本>" `
  --params "导出 H.264; <导出分辨率/fps/码率/质量/硬件编码>; 项目 3840x2160@30; 色彩源 bt709 limited" `
  --input "assets\pseudo4k\source_4k.mp4" --export "C:\rt\exports\pseudo4k_true_capcut.mp4" `
  --ref "assets\pseudo4k\source_4k.mp4" --notes "手工导出步骤见 checklist；无 CLI" `
  --machine "$env:COMPUTERNAME" --out "results\demo\pseudo4k_true_capcut.json"
```

**注意**：伪 4K 的“假导出”在剪映里不能靠质量档自然出现；要构造假阳性，按 spec 的可选基线用
`source_1080.mp4` 进 4K 项目放大导出，或者用 harness 的 ffmpeg 模拟管线。color 的假导出也不要靠
“开了调色”来模拟；用固定曲线/错误色彩管理构造偏移，并把改了什么写进 notes。

## 7. 给适配器工作的集成清单

- `record.py` 的 `--app` 用编辑器名 + 版本，`--params` 写关键参数，`--notes` 写实际步骤与偏差；
  `--export` 路径保持可读（verify 全量会用它重算 metrics）。
- 先用 `python tools\verify_all.py --fast` 校验 schema 与命名一致性，再跑全量；若追加了新的
  `experiment`，还需在 `tools/verify_all.py` 里加一段真/假断言（见 [docs/verify.md](../docs/verify.md)）。
- 编辑器导出食谱是**未实测**的模板；已实测的是 ffmpeg 模拟管线和 `verify_all.py` 的断言。写报告、
  更新 `adapters/README.md` 时保持这条边界。
- `.epr` / `.setting` / 脚本本身也应纳入记录：`.epr` 含有码率、硬件编码、音频等选项；
  换版本或 GPU 后重跑并记新版本，不要把不同机器的 preset 混在一个实验里。
