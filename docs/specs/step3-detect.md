# 任务卡：检测

## 目标

按 `docs/attribution-spec.md` 实现基期计算、阈值检测和同区域合并，接入巡检并写入 `app.anomalies`。为模拟器补充可选的“活动变化”场景。

## 不做什么

不做拆解、取证和归因，不提供异常列表接口和页面，不改变默认模拟数据。

## 新增依赖

无。计算量很小，用标准库的 `Decimal` 和 `Fraction` 实现，不引入 pandas。

## 方案

- `modules/analysis/baseline.py`：基期窗口、有效日和已知异常日。
- `modules/analysis/detection.py`、`detection.yaml`：阈值、判定和合并。
- `modules/analysis/anomaly_store.py`：经语义层分段取逐日数据，在持有租约的事务里覆盖写入。
- `simulator`：新增 `--scenario campaign | clean`。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 规格中的基期、检测、合并例子 | 与手算结果一致 |
| 默认模拟数据 | 四个区域各一个事件，预埋对象被检出 |
| 无异常数据 | 没有区域级误报，其他误报很少 |
| `campaign` 场景 | 活动所在渠道的 GMV 下降被检出 |
| 重跑同一窗口 | 记录不重复，编号不变 |
| 基期样本不足的对象 | 跳过并记入巡检结果 |
| 重新灌数 | 清空旧的异常记录 |

## 测试

`backend/tests/unit/test_detection.py`、`backend/tests/unit/test_detection_sim.py`、`backend/tests/integration/test_detection_patrol.py`。
