# 任务卡：评测报告页

## 目标

按已确认的原型实现评测报告页 `/evals`，读取仓库里的真实评测结果，并补一页归因切片讲解 `docs/attribution-overview.md`。

## 不做什么

不在页面上发起评测，不改动已有评测结果和原型页面。

## 新增依赖

无。

## 方案

- `modules/report/evaluation.py` 在启动时读取 `backend/evals/results` 及其下一级目录中的 `attribution.json`、`compare.json`、`regression.json`。每个文件是一轮真实运行，按时间排序。后续完整轮次用 `--out backend/evals/results/新目录` 保存即可进入趋势；归因需同时加 `--official`。调试运行、中途停止的运行和同一题集的子集不展示。
- 三类评测分标签展示，趋势只连接同类评测。只有一轮时画一个点并说明。
- `GET /api/evaluations` 返回汇总，所有登录账号可读。`GET /api/evaluations/{run_id}/cases` 返回逐题明细，仅管理员可读。
- 页面放在 `frontend/src/features/evals`，挂载方式与指标字典相同。
- 端到端测试使用真实的管理员登录，`E2E_NO_DATA=1` 让独立环境跳过灌数。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 未登录访问接口 | 401 |
| 普通账号读取汇总 | 总体、置信区间、逐题胜负计数、McNemar、成本、延迟、分类统计和趋势，不含题目 |
| 普通账号读取明细 | 403，不论轮次是否存在 |
| 管理员读取明细 | 逐题结果和失败说明，可按结果和类别筛选；轮次不存在返回 404 |
| 某份结果无法解析、不完整或属于调试 | 略过该份并提示数量，其余照常展示 |
| 没有结果或读取失败 | 空状态或重试入口 |

## 测试

`test_baseline_stays_out_of_product` 原先禁止产品代码出现 `evals` 字样，现在只放行结果目录这一处路径，导入评测代码仍被禁止。

`backend/tests/unit/test_eval_reports.py`、`backend/tests/integration/test_eval_api.py`、`frontend/e2e/evals.spec.ts`。
