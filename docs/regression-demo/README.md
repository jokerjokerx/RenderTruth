# 版本回归夹具（synthetic fixtures）

用途：真跑验证 `tools/regress.py` 的三类判定（回归、阈值内微漂、不可比）。

夹具全部为合成记录（DemoEditor，app 名称与文件名均为虚构），不依赖 FFmpeg 或素材。

## 复跑

```powershell
python docs/regression-demo/build_demo.py
```

退出码 0 = 三个夹具的实际退出码均等于预期且报告断言通过；非 0 = 夹具断言失败。

## 产物

- `docs/regression-demo/thresholds.json`：阈值配置（dE2000 类 abs=2.0，dB 类 abs=0.5，其余默认 abs=0.1 且 rel=0.05）。
- `docs/regression-demo/fixtures/<name>/{old,new}/record.json`：合成 old/new 记录。
- `docs/regression-demo/reports/<name>.json`：每次运行的完整 report。
- `results/demo/regression_demo.json`：汇总（含断言结果、退出码、stdout 表与完整 report）。

## 夹具

- `fixture1_signal_flip_and_metric`：mean_dE2000_vs_ref 0.30 -> 3.40（阈值 2.0），signal false -> true；预期 2 条 regression，exit 1。
- `fixture2_small_drift`：各指标都在阈值内，custom_metric 未显式配置（标记 `[unthresholded]`）；预期 0 条 regression，exit 0。
- `fixture3_unpaired`：export 文件名改变导致无配对，old/new 各列 unpaired；不报回归，exit 0。

## 手工复跑

```powershell
python tools/regress.py --old docs/regression-demo/fixtures/fixture1_signal_flip_and_metric/old/record.json --new docs/regression-demo/fixtures/fixture1_signal_flip_and_metric/new/record.json --thresholds docs/regression-demo/thresholds.json
$LASTEXITCODE
```
