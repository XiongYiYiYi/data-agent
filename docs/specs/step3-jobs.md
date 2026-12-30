# 任务卡：任务表和巡检

## 目标

建立 `app.jobs`、`app.anomalies`、`app.tasks` 三张表，实现后台任务执行和巡检入口。规则见 `docs/attribution-spec.md`。

## 不做什么

不实现检测（下一个任务），不提供异常列表接口和页面，不实现任务确认和状态流转。

## 新增依赖

无。

## 方案

- `modules/runtime/jobs.py`：入队、领取、租约续期、重试、去重和执行循环。处理器由 `main` 注册。
- `modules/analysis/patrol.py`：登记巡检，按任务记录的范围执行。
- `POST /api/patrols`、`GET /api/patrols/latest`，仅管理员。
- `PATROL_ON_STARTUP` 默认关闭，由 `.cursor/start.sh` 和后端镜像开启，避免影响已有测试、端到端测试和评测。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 开启自动巡检后启动 | 以系统身份、全部区域范围巡检近 7 天 |
| 同一时钟版本再次启动 | 不重复巡检 |
| 管理员手动重跑 | 202，发起人为管理员；已有未完成巡检时返回它 |
| 总部或区域账号重跑 | 403 |
| 执行出错 | 按退避时间重试，最多 3 次 |
| 执行者失联 | 租约到期后被接手，原执行者不能写回结果 |
| 默认配置启动 | 不登记巡检，不启动执行循环 |

## 测试

`backend/tests/integration/test_jobs.py`。
