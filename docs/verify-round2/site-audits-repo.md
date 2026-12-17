# RenderTruth 仓库卫生与 GitHub 就绪度审计（第二轮）

- 审计对象：`<repo-root>`（分支 `main`，HEAD `c517bdfbaf77f3da5f549f748e43494b5600de6d`，无 remote）
- 审计方式：只读检查，不修改既有文件、不 `git commit`/`git push`；本报告为唯一新增文件
- 审计时间：2026-12-16（本地）
- 结论：**通过（0 阻断项）**。可推送到 GitHub；Pages 需在仓库 Settings → Pages 选 GitHub Actions。仅有少量非阻断建议，见第 5 节。

## 1. Git 卫生与提交闭合性

| 检查项 | 结果 |
| --- | --- |
| `git status --short` | 空（工作区干净，`untracked-files=all` 也为空） |
| `git diff --exit-code` / `git diff --cached --exit-code` | 均 exit 0（无未提交改动） |
| 分支 / HEAD | `main` / `c517bdfbaf77f3da5f549f748e43494b5600de6d` |
| 提交历史 | 单条根提交：`Initial public release: 9 experiments, verification harness, report site` |
| 作者 / 提交者 | `RenderTruth <rendertruth@localhost>`（author 1797435437 -0800，committer 1797435469 -0800） |
| 提交闭合性 | `git fsck --full` 无输出（无悬空/损坏对象）；`git ls-tree -r HEAD` = 85 项，与 `git ls-files` 的 85 项一致；无 staged/工作区差异 |
| remote / tag | 无 remote、无 tag（符合“无 remote”的当前状态） |
| 产物/垃圾文件 | 无 `.pyc`、`__pycache__`、`*.bak`、`*~`、`*.tmp`、`.env`、`assets/` 被跟踪；仅 `site/` 报告站产物与 `results/demo/verify_report.json`、`results/demo/regression_demo.json` 等文档化产物被有意跟踪 |
| 跟踪文件总体积 | 85 个文件合计 1,278,974 bytes，全部为文本/UTF-8（二进制 0 个） |

**忽略规则验证：** `git check-ignore -v assets/` 命中 `.gitignore:1:assets/`；`git ls-files` 不含任何 `assets/` 文件，本地产出目录 `assets/`（audio/color/fps/hdr/hwenc/multigen/pseudo4k/subs）处于 ignored 状态；`tools/__pycache__/` 也为 ignored。

**关于 scripts：** 仓库没有名为 `scripts/` 的目录（不属于缺漏）；素材/实验/验证脚本均位于 `tools/` 并被跟踪：`gen_assets.py`、`gen_hdr.py`、`gen_audio.py`、`gen_subs.py`、`analyze.py`、`analyze_hdr.py`、`analyze_audio.py`、`analyze_subs.py`、`exp_multigen.py`、`exp_hwenc.py`、`record.py`、`regress.py`、`verify_all.py`、`build_site.py`、`plugins.py`、`rtcommon.py`。

**漏文件检查：** README 中 18 个 Markdown 相对链接全部可解析（0 缺失）；代码引用的 20 个 `tools|specs|docs|adapters|results` 路径中，自动扫描的 2 个“缺失”均为误报/非当前文件：
- `docs/codec-parity.md`：README 第 16 行外部 GitHub 链接自带路径，不是仓库引用；
- `specs/thresholds.json`：README 第 124 行 Roadmap 计划项，尚未落地，非快速开始路径。

## 2. README 快速开始与实际文件

| README 引用 | 存在性 |
| --- | --- |
| `tools/gen_assets.py` / `tools/analyze.py` / `tools/verify_all.py` / `tools/build_site.py` / `tools/record.py` | 全部存在且已被跟踪 |
| `assets/fps/source_60fps.mp4`（analyze 示例输入） | 本地存在（assets 已忽略） |
| `assets/color/source_bars.mp4`（record 示例 ref 输入） | 本地存在 |
| `assets/pseudo4k/source_4k.mp4`（相关示例） | 本地存在 |
| `docs/verify.md`、`docs/report-site.md`、`docs/regression-demo/README.md`、`LICENSE`、`CITATION.cff`、`.gitignore`、`.github/workflows/pages.yml` | 全部存在且被跟踪 |

- README 第 40 行声称“当前 24 条记录、8 个实验、19 个软件名”，与 `site/site_manifest.json` 的 `record_count=24`、`experiment_count=8`、`app_count=19`（audio 4、color 2、fps 2、hdr 2、hwenc 4、multigen 2、pseudo4k 2、subs 6）完全一致。
- `results/` 下被跟踪的 JSON 共 26 个 = 24 条 record + `regression_demo.json` + `verify_report.json`（后两者为非记录报告），记录数无误。
- 说明：本轮为仓库卫生审计，未重新执行 `verify_all.py`（避免生成/改动 `results/demo/verify_report.json` 污染工作区），因此 README 第 38 行 “71 PASS / 0 FAIL / 1 SKIP” 的运行结果未在本轮复核；命令与入口文件均存在。
- README 中“9 项实验”含第 9 项版本回归（`regress.py` 夹具型实验，不产生 results record）；报告站 8 个实验为 8 个可产记录的实验，两者不矛盾。

## 3. 仓库元数据与 GitHub 配置

### LICENSE
- 标准 MIT License 全文完整（21 行），版权行 `Copyright (c) 2026 RenderTruth contributors`。
- 与 README 第 132 行、`CITATION.cff` 的 `license: MIT` 一致。

### CITATION.cff
- PyYAML 解析成功；字段：`cff-version: 1.2.0`、`message`、`title`、`version: 0.1.0`、`license: MIT`、`authors: [{name: "RenderTruth contributors"}]`（`name` 为 CFF 允许的机构/贡献者实体写法）。
- 必需字段齐备，YAML 合法。非阻断建议：发布到 GitHub 后补充 `repository-code` / `url` / `date-released`，便于 GitHub 引用卡片显示链接。

### .gitignore
- 当前规则：`assets/`、`__pycache__/`、`*.pyc`、`.venv/`、`*.log`、`.DS_Store`、`Thumbs.db`。
- 覆盖了大素材、Python 缓存与常见 OS 垃圾文件；当前无敏感文件/密钥被跟踪。可选建议：若未来引入本地环境变量，补充 `.env`（当前仓库不存在，无风险）。

### .github/workflows/pages.yml
- YAML 解析成功（PyYAML 会把未加引号的 `on:` 读成布尔键 `True`，这是 YAML 1.1 解析器行为，GitHub Actions 按 YAML 1.2 正常识别为 `on`，非错误）。
- 触发：`push` 到 `main` 且路径命中 `site/**` 或 `.github/workflows/pages.yml`，并支持 `workflow_dispatch`。合理（站点产物已提交在 `site/`，无需在 CI 重新构建）。
- 权限：`contents: read`、`pages: write`、`id-token: write`，符合 GitHub Pages 官方部署要求，权限最小化合理。
- 部署步骤：`actions/checkout@v4` → `actions/configure-pages@v5` → `actions/upload-pages-artifact@v3`（`path: site`）→ `actions/deploy-pages@v4`；job 使用 `environment: github-pages` 且 `url: ${{ steps.deployment.outputs.page_url }}`，步骤顺序与版本合理。
- 唯一值得注意的小项：`concurrency.cancel-in-progress: true`。GitHub Pages 官方起始模板通常为 `false`，以免后一次推送取消正在进行中的 Pages 部署；当前设置功能可用，但建议改为 `false`（或接受“只保留最新一次部署”的行为）。
- 运行前提：推送到 GitHub 仓库后，需在 Settings → Pages 将 Source 设为 **GitHub Actions**；当前仓库没有 remote，因此 workflow 尚未在远端验证。工作流只发布已提交的 `site/`，不会自动重新生成站点；若担心 `site/` 过期，可选增加一步 `python tools/build_site.py` 并校验 `git diff --exit-code -- site`（非阻断建议）。

## 4. 全仓安全与路径扫描

**方法：**
1. 自写 Python 扫描脚本（临时文件，未入仓）对 `git ls-files` 的 85 个被跟踪文件逐行执行正则扫描；因全部为 UTF-8 文本，无跳过文件。
2. ripgrep 复核：`rg -n --hidden --glob '!.git/**' -i -e '<私钥/token/凭证模式>' .`（退出码 1 = 无命中，且遵守 `.gitignore` 排除 assets）。
3. `.git` 本身不计入被跟踪文件扫描；无 remote、无历史提交所以不存在历史泄密面（仅 1 个 commit）。

**密钥/令牌/私钥：**
- Python 扫描 0 命中；rg 0 命中。检查模式覆盖：`-----BEGIN ... PRIVATE KEY-----`、`ghp_/gho_/ghs_/github_pat_`、`AKIA...`、`AIza...`、`xox[baprs]-...`、`sk-...`、`Bearer <token>`、`password/secret/api_key/access_token` 赋值字面量、`scheme://user:pass@` URL 凭证。
- 结论：无密钥、令牌、私钥或硬编码凭证；无二进制文件需要额外检查。

**个人路径/绝对路径残留：**
- `C:\Users` / `视屏` 命中 0（Python 与 rg 均为 0）。
- 其余 Windows 绝对路径命中 20 处，全部是**文档示例/环境依赖说明**，非个人目录泄露：
  - `README.md:90`：`D:/exports/capcut_bars.mp4`（record 示例导出路径）；
  - `tools/record.py:7`：docstring 中 `--export D:/exports/capcut_4k.mp4`（示例）；
  - `adapters/automation-recipes.md` 14 处：`C:\rt\...` 模板路径、Resolve 脚本环境变量、`C:\ProgramData\Blackmagic ...`、Premiere/AME 示例；
  - `specs/08-subtitles.md:34,99`：`C:\Windows\Fonts\arial.ttf` / `msyh.ttc`（字体依赖说明）。
- 结论：无本机用户目录/中文目录等环境残留；上述示例路径在公开仓库中可接受（README 第 119 行也说明“记录中的输入/导出路径在公开版本中已改写为仓库相对路径”，实测 results 中未发现绝对路径）。

**大文件：**
- 被跟踪文件中 >5MB：**0 个**。
- 最大 6 个被跟踪文件：`site/index.html` 210,226 B、`site/data.js` 113,159 B、`site/experiment-subs.html` 75,798 B、`tools/build_site.py` 54,633 B、`site/experiment-multigen.html` 40,994 B、`tools/verify_all.py` 35,756 B。全部远低于 GitHub 50MB 警告/100MB 拒绝阈值。
- 大体积 `assets/`（包括 `hwenc/source.mp4` 约 83MB 等）已被 `.gitignore` 排除，仅本地存在，可由 `tools/gen_assets.py all` 重建。

## 5. 风险与建议（均非阻断）

| 级别 | 项 | 建议 |
| --- | --- | --- |
| 低 | Pages workflow `cancel-in-progress: true` | 改为 `false` 以贴合官方模板、避免取消正在进行的部署 |
| 低 | Pages workflow 不校验 `site/` 是否与 `results/` 一致 | 可选：部署前重建并 `git diff --exit-code -- site`，或在 CI 中加 drift 检查 |
| 低 | `CITATION.cff` 缺 repository/url/date-released | 发布仓库后补齐，GitHub 引用卡片更完整 |
| 信息 | 无 remote、无 tag；作者邮箱 `rendertruth@localhost` | 推远端前设置 repository URL / 作者邮箱，并在 GitHub Pages 将 Source 设为 GitHub Actions |
| 信息 | README 运行统计（24 记录 / 8 实验 / 19 软件名）当前正确 | 后续新增记录后同步更新 README 数字并重建 `site/` |

## 6. 关键复现命令

```powershell
git status --short
git diff --exit-code; git diff --cached --exit-code
git branch --show-current; git rev-parse HEAD
git log --format="%h|%an|%ae|%ad|%s" --date=iso
git fsck --full
git ls-files | Measure-Object -Line
git check-ignore -v assets/
git status --short --ignored
python -c "import yaml; print(list(yaml.safe_load(open('.github/workflows/pages.yml', encoding='utf-8')).keys()))"
rg -n --hidden --glob '!.git/**' -i 'C:\\Users|视屏|BEGIN [A-Z ]*PRIVATE KEY|ghp_|github_pat_|AKIA|AIza|xox[baprs]-|sk-|Bearer '
python tools/build_site.py   # 仅作站点重建（本轮未执行，以免改动已跟踪 site 文件；其幂等性已在上一轮验证）
```

## 7. 最终结论

- 仓库卫生：**PASS**（工作区干净、单根提交闭合、`git fsck` 无异常、无漏跟踪、无垃圾产物）。
- GitHub 就绪度：**PASS**（LICENSE/CITATION/.gitignore/Pages workflow 均有效且自洽）。
- 安全扫描：**PASS**（0 密钥/私钥/令牌、0 个人路径残留、0 超 5MB 跟踪文件）。
- 阻断项：**0**；建议项：上述 4 条低级别优化。
