# 任务卡：异常与任务页

## 目标

按已确认的原型实现正式页面：异常与任务列表、任务详情、创建任务入口、推进时间、审核存档，以及评测报告里的效果验证部分。补一页讲解文档 `docs/action-overview.md`。

## 不做什么

不改验证算法、门槛、权限和模拟器，不改已有测试和原型，不给任务列表加分页。

## 新增依赖

无。

## 方案

- 页面放在 `frontend/src/features/workbench`，复用归因卡片和格式化函数。主导航保留“异常”，页内用标签切换 `/anomalies`、`/tasks` 和 `/clock`。
- 异常详情、工作台归因卡片和重新分析结果共用创建入口 `Suggest`，候选和不能创建的原因都来自 `GET /api/task-candidates`。
- 任务和候选增加 `goal`、`sample` 两个展示字段，由后端按固定门槛生成；`GET /api/tasks` 增加 `advanced`，用来区分推进后的自动巡检；增加 `events`，按去重规则给出最近窗口里各事件对应的任务。
- 写操作带幂等键，任务操作另带版本号。同一请求失败后重试沿用原键，遇到 409 时重新读取任务。确认执行和推进时钟前再核对一次业务日期。
- 推进记录里的验证结果由任务的出结果日推算。巡检结果取自 `GET /api/anomalies`，只对最近一次推进展示。
- `GET /api/evaluations` 增加 `effects` 汇总，逐个任务的明细走 `GET /api/evaluations/{run_id}/effects`，仅管理员可读。
- `scripts/e2e_server.py` 支持 `E2E_OVERRIDES`，为重新分析的测试准备无效任务。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 主因为投放削减的异常或归因卡片 | 显示建议动作，可创建任务 |
| 原因未确认 | 说明不生成任务 |
| 同一对象已有任务 | 显示已有任务的状态和链接 |
| 观察期内 | 只显示进度和走势 |
| 推进到出结果日 | 显示结论、走势、前后对比和计算说明 |
| 无效任务 | 可重新分析一次 |
| 普通账号打开 `/clock` 或待审核任务 | 没有推进入口和审核表单 |
| 区域账号打开其他区域的任务 | 提示不存在或无权查看 |
| 非管理员读取效果评测明细 | 403 |

## 测试

`frontend/e2e/tasks.spec.ts`、`backend/tests/unit/test_effect_reports.py`、`backend/tests/integration/test_effect_eval_api.py`。
