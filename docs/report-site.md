# RenderTruth 报告站（静态生成器）使用说明

`tools/build_site.py` 扫描 `results/**/*.json`，把其中的实测记录生成为**完全离线**的静态报告站（无 CDN、无 fetch、无外部字体/脚本依赖，`file://` 双击 `site/index.html` 即可打开）。

## 快速开始

在仓库根目录执行（PowerShell / bash 均可）：

```powershell
python tools/build_site.py
# 显式指定输入/输出目录：
python tools/build_site.py --results results --out site
```

常用参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--results DIR` | `results` | 递归扫描 `*.json` 的根目录 |
| `--out DIR` | `site` | 产物目录（会自动创建，保留与站点无关的文件） |

生成完毕会在终端打印构建统计与 `site/site_manifest.json` 的位置；如果发现非法的记录 JSON，会在统计的 `errors` 列表与 `skipped_json_files` 中列出，但不会阻断其余记录的构建。

## 产物清单（`site/` 默认）

| 文件 | 作用 |
| --- | --- |
| `index.html` | 首页：计数（记录 × 实验 × 软件 × 版本）、全部记录表格、筛选/搜索/排序、行内展开完整 metrics JSON；`<noscript>` 下保留一份纯静态的 HTML 兜底表格（所有文本均已 HTML 转义） |
| `experiment-<slug>.html` | 每个实验一个页面，自动按该实验过滤；导航链接指向对应页 |
| `data.js` | `window.RT_DATA = [...]`，内嵌在首页与实验页里，`file://` 下可直接加载 |
| `app.js` | 纯原生 JS：筛选、搜索、排序、展开行、hash 路由 `#exp=<实验名>` |
| `style.css` | 站点样式（响应式，窄屏下侧栏折叠到顶部） |
| `site_manifest.json` | 机器可读的构建清单（`kind: site_manifest`，记录数、实验计数、软件/版本计数、产物文件名），确定性写入、不含时间戳；**不写入 `results/`**，不会干扰其它读取 results 的工具 |

`experiment_<exp>` 的文件名由实验名 sanitize 为 `[a-z0-9-]`；非 ASCII 或特殊字符实验名会被安全替换，原始实验名仍保存在页面标题与数据中。

## 页面功能

**先看数据来源**：首页和每个实验页顶部列出该页收录记录的来源范围（筛选前），每条记录在软件名下也有标识。输入目录下的 `demo/` 子目录属于示例集；直接以名为 `demo` 的目录作为 `--results`，其中所有记录也按示例处理。其他路径只标为「其他来源 · 待核对」，不会因为软件名写着某个编辑器就升级为已验证实测。展开某行可按「来源文件」在输入目录找到原始记录，核对软件版本、素材和导出设置。以上说明在关闭 JavaScript 时也可用。

- **顶部计数**：记录数、实验数、软件数、版本数。
- **侧栏筛选**（CSS 隐藏、纯本地状态）：
  - 实验名（复选，组内 OR）
  - 软件名（复选，组内 OR）
  - 版本（复选，组内 OR）
  - 信号：`全部` / `有判据未通过（FAIL）` / `已测判据通过（PASS）` / `未判定`（单选）
  - 搜索框：多关键词空格分隔，AND 匹配；匹配范围含 id、实验、软件名/版本、导出参数、备注、全部 metrics 与 signals 的 JSON 文本
- **排序**：时间新→旧（默认，缺失时间的记录排在最后）、时间旧→新、实验名、软件名。
- **每行展开**：右侧按钮「展开」显示完整 `metrics` JSON（`<pre>` 原样格式化）、信号明细（名称/取值/触发状态）、备注与跳过原因。
- **实验页**：`experiment-pseudo4k.html` 等，带专属横幅并自动套用该实验筛选；首页的「实验」列链接到对应实验页。
- **信号徽章只评价记录中已测的判据**：任何一个有效判据未通过 → FAIL；没有失败、且所有非参考判据都有结果并通过 → PASS。只有参考信息、没有信号、有未确定判据而无已知失败，或已跳过 → 未判定。PASS 不等于编辑器整体质量达标。
- **看方向而不是只看 true/false**：在内置 `subs` 中，`all_clear=true` 代表通过，`reference_used` 只是信息；在 `hwenc` 中，`actual_bitrate_within_10pct`、`psnr_avg_ge_35db`、`vmaf_ge_90` 为 true 是对应判据通过。没有有效 VMAF 均值时，即使历史记录带着该布尔值也不下结论。其余原始缺陷标志默认仍是 true 表示触发；不根据插件字段名猜方向。原始 metrics 不改动。

## Schema 容错

生成器不写死实验名，按记录内容识别：

- **识别 record**：对象含 `experiment`（或 `exp`/`test`）且含 `metrics`，或含 `schema` + (`id` 或 `app` 或 `captured_at` 或 `export`)。会跳过：`site_manifest.json`、`*_manifest.json`、`kind`/`type` 为 `manifest`/`index`/`metadata` 的汇总文件、`verify_report.json` / `regression_demo.json` 之类的非记录报告、仍可解析但缺少关键字段的对象。
- **字段缺失**：`app` 可以是字符串或 `{name, version}` 对象；`captured_at` 可缺失（表格显示 `—`，排序置后）；`signals` 可缺失；`skipped` 记录照常保留并标注；`metrics` 任意嵌套 JSON 原样保存在 `data.js` 与展开区。
- **关键指标摘要**：对已知实验（pseudo4k / fps / color）映射常用指标字段；未知实验会尝试取顶层标量指标，取不到时表格显示 `—`，但完整 metrics 永远可在展开行中看到。新增实验无需改生成器。

## 新增实验记录后重建

1. 把新记录 JSON 放到 `results/<任意子目录>/<name>.json`（schema 见 `tools/record.py`）。
2. 在仓库根运行 `python tools/build_site.py`。
3. 核对终端输出：`record_count` 应等于 `results/` 下的记录 JSON 数量（非记录 JSON 会列在 `skipped_json_files`）；`errors` 应为空。
4. 刷新 `site/index.html`（或重新打开 file:// 页面）即可，无需改 `app.js`/`style.css`/HTML。

注意：`site/app.js` 与 `site/style.css` 是**手写的源资源**，由生成器按原样复制到输出目录（当 `--out` 指向别的目录且该目录还没有这两个文件时，会从仓库默认 `site/` 复制）。不要在没有备份的情况下让别的东西覆盖它们；`index.html`、`data.js`、`experiment-*.html`、`site_manifest.json` 才是每次构建完全重写的产物。

## 发布

- **直接离线使用**：双击 `site/index.html`（或把整个 `site/` 目录拷给别人），无需服务器、无外网请求。
- **GitHub Pages**（任选一种）：
  - 把生成的目录设为 Pages 的发布目录：`python tools/build_site.py --out docs`，然后 GitHub 仓库 Settings → Pages → Source 选 `main` 分支的 `/docs` 目录。
  - 或交给 Actions：在 CI 里执行 `python tools/build_site.py --out site`，把 `site/` 作为 Pages artifact 上传发布。
- **任意静态托管**：把 `site/` 目录的所有文件上传到 Nginx / Apache / S3+CloudFront / Netlify / Cloudflare Pages 等即可（纯静态、相对路径）。子路径部署（如 `https://user.github.io/RenderTruth/`）同样可用，页面内链接都是相对路径。
- 本地起服务预览（可选，非必需）：`python -m http.server 8000 -d site`，访问 `http://127.0.0.1:8000/`。

## 校验命令

```powershell
python -m py_compile tools/build_site.py
python tools/build_site.py
node --check site/app.js
node --check site/data.js
```

- **已提交的站点是否过期**：运行 `python -m unittest discover -s tests -p "test_report_assets.py" -v`。测试从干净目录重建，逐字节比对首页、实验页、数据和清单，并列出缺失、过期或多余的实验页；不会修改你的工作目录。CI 会在 `results/` 或 `site/` 单独变更时运行这个检查。若失败，运行 `python tools/build_site.py` 并提交对应产物。不要手动更改历史记录的换行以消除差异，原始记录的字节也是哈希证据。
- **幂等性**：输入不变时连续两次构建，`site/` 下所有文件字节完全一致（写入前比较内容，无时间戳）。若同时有其它 agent 正在写入 `results/`，两次构建之间记录数变化会导致产物变化，这是输入变化而非构建器非确定性。
- **XSS/转义**：`data.js` 把 `< > &` 转成 `\u003c \u003e \u0026`（并转义 U+2028/U+2029）；HTML 兜底表与页面文本全部走 `html.escape`；客户端渲染只使用 `textContent`/`setAttribute`，不拼 `innerHTML`。可在临时 results 目录放一条 metrics 含 `<script>` 的记录做回归。
- **数据文件大小**：所有记录内嵌在 `data.js`；离线站点适合 `file://`。记录达到数千条时初始加载/筛选会变慢（纯客户端全量渲染），但功能不受影响。
