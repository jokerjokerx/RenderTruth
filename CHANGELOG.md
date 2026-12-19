# 变更记录

## Unreleased

以下改动已合入 `main`，未打版本标签或发布 GitHub Release。

### 版本回归与 CI

- 两份记录的素材同名、但已知输入摘要不一致时，列为未配对，不再据此判回归。缺失摘要的旧记录仍可按名称回退配对。可给 `tools/regress.py` 加 `--min-pairs N` 要求至少 N 组可比素材：**0** 无回归且满足门槛，**1** 已检出回归（优先），**2** 输入或参数错误，**3** 证据不足。默认不设门槛；退出 0 不等于有可比样本。（[#1](https://github.com/jokerjokerx/RenderTruth/pull/1)、[#4](https://github.com/jokerjokerx/RenderTruth/pull/4)）
- `--out` 不能与输入记录或阈值重合；如果按目录扫描输入，JSON 报告须另存到输入树之外。新报告写完整后才替换旧报告，写入失败返回 2。（[#6](https://github.com/jokerjokerx/RenderTruth/pull/6)）
- 为 Python 改动新增独立于 Pages 发布的 CI 检查：编译并运行标准库测试。它不替代需 FFmpeg、ffprobe 和 NumPy 的媒体对照。（[#2](https://github.com/jokerjokerx/RenderTruth/pull/2)）

### 帧率实验

- N 帧只有 N−1 对相邻帧，首帧不可能重复上一帧。两秒合成对照：原生 60fps 的重复率为 0/119，30fps 补为 60fps 的为 60/119；归档的旧口径测量值未改写。（[#3](https://github.com/jokerjokerx/RenderTruth/pull/3)）
- FPS 分析新增 `repeat_token_runs`，给出可读帧编号连续重复的位置（解码帧从 0 开始，含两端）及重复帧对数。仅位置移动不会触发数值回归，重复率变化仍会参与比较。该结果用于带编号的测试素材，不是对任意静止画面的“假帧”判定。（[#5](https://github.com/jokerjokerx/RenderTruth/pull/5)）

### 离线报告站

- 索引页和各实验页会标出来源和记录数，关闭 JavaScript 时也能看到每行的演示标记。归入 demo 目录的记录是演示；其他目录不因此成为经过验证的编辑器实测。帧率页面区分编号重复与像素近似静止。现有站点由 26 条记录生成 8 个实验页及 1 个索引页，不改写原始 JSON。（[#7](https://github.com/jokerjokerx/RenderTruth/pull/7)）

**验证边界：** [#6](https://github.com/jokerjokerx/RenderTruth/pull/6) 的三个既有回归夹具退出码均符合预期；在 [#7](https://github.com/jokerjokerx/RenderTruth/pull/7) 的完整环境中 30 项测试通过，九个离线页面可从同一数据逐字节重建。媒体结果来自 FFmpeg 合成对照，不是剪映、Premiere Pro 或 DaVinci Resolve 的实测。
