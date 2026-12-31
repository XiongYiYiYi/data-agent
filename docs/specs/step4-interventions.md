# 任务卡：干预事件

## 目标

按 `docs/action-spec.md` 第 4 节，在确认任务的同一事务里写入干预事件。模拟器追加数据时读取事件，按隐藏参数决定有效、延迟或无效，并加入自然回升。真值只写入 `eval`。

## 不做什么

不实现效果验证、误判率评测和页面，不改动默认生成的初始数据。

## 新增依赖

无。

## 方案

- `app.intervention_events` 每个任务至多一条，`biz_writer` 只读。
- `simulator/intervene.py` 按种子和对象决定效果，`generate.py` 只在追加的日期上应用。
- 每个事件的真值由 `eval_rw` 写入 `eval.intervention_truth`，先于业务数据提交。
- `eval.sim_runs.overrides` 可按异常类型指定效果，供测试和评测使用。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 确认任务，或重复提交同一次确认 | 恰好一条干预事件，生效日为确认当天 |
| 驳回、确认失败或事务回滚 | 没有干预事件 |
| 立即有效 | 生效日起恢复正常，补货当天入库任务给定的件数 |
| 延迟生效 | 生效日后第 3–5 天起恢复 |
| 无效或不干预 | 异常持续；恢复预算仍写入新预算 |
| 自然回升 | 无论是否干预，从追加第一天起好转 |
| 对象或动作与预埋异常不符 | 真值记为无效 |
| 分多次推进 | 数据与一次推进相同 |
| `app_rw`、`biz_writer` 读取真值 | 拒绝 |

## 测试

`backend/tests/unit/test_interventions.py`、`backend/tests/integration/test_interventions.py`。
