# 任务卡：基线

## 目标

用同一模型实现直接生成 SQL 的基线，在回归集上与本系统对比，并写一页问数切片讲解。

- `backend/evals/baseline.py`：基线。提示词包含语义层用到的表结构、指标口径、维度取值、当前日期、默认时间范围、账号范围，以及澄清、拒答、越权和追问规则。只用于评测。
- `backend/evals/values.py`：双方共用的按数值判定和 McNemar 检验。
- `backend/evals/compare.py`：两边在同一时段、同一临时库上同时各跑一轮，输出 `results/compare.json` 和 `results/compare.md`。分析写在 `results/compare-analysis.md`。
- `docs/ask-overview.md`：问数切片讲解。

## 不做什么

私有留出集、评测报告页。不修改本系统的提示词和回归集题目。

## 新增依赖

无。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 基线生成的 SQL | 以被测用户的只读角色在只读事务中执行单条查询，超时 10 秒，最多 500 行 |
| 输出格式或 SQL 有误 | 把错误交给模型修正，最多两次 |
| 追问 / 澄清 | 带上上一轮问题和 SQL / 给出候选指标，选定后继续查询 |
| 列名、列顺序、行顺序不同，合理舍入，百分比或小数写法 | 算通过。排行题要求顺序正确，并列可互换 |
| 环比题 | 本期加上期值、变化率或差值之一，或只给变化 |
| 拒答题和越权题 | 拒答或无权限都算通过；修正次数用完不算 |
| 每题 | 最多 3 次取多数。本系统同一批执行同时按原口径判定 |
| 数据覆盖不足题 | 单列，只比数值并另记提示次数，不计入主对比 |
| 报告 | 样本量、置信区间、分类对比、逐题胜负、McNemar 检验、成本、延迟、失败案例和局限 |

## 运行和测试

`PYTHONPATH=backend uv run python -m evals.compare [--only 编号或类别] [--out 目录]`。离线测试见 `backend/tests/unit/test_baseline.py` 和 `backend/tests/integration/test_baseline_run.py`。
