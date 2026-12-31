# 任务卡：失败收集

## 目标

写出质量闭环规格 `docs/improve-spec.md`，实现失败案例表、自动收集与合并、标注接口。

## 不做什么

不起草变更，不做页面。

## 新增依赖

无。

## 方案

- `app.failure_cases` 保存案例，`app.failure_occurrences` 保证同一次执行只计一次。
- `modules/feedback/cases.py` 负责收集和标注。`TurnRunner` 在写完执行记录后收集，`FeedbackService` 在保存点踩后收集。
- 接口在 `api/improve.py`。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 点踩、拒答、校验失败、执行出错 | 各生成一条待标注案例 |
| 无权限、取消、成功、验证流程 | 不收集 |
| 同一范围重复问同一问题 | 合并并累加次数 |
| 收集出错 | 回答和评价照常返回 |
| 标注 | 按原因流转；需要改代码缺说明 422；重复标注 409 |
| 非管理员访问 | 403 |

## 测试

`backend/tests/integration/test_failure_cases.py`。
