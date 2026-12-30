# 开发约定

面向电商经营团队的数据分析 Agent。完整方案见 `docs/plan.md`，进度见 `docs/progress.md`。

## 命令

- 启动依赖：`docker compose up -d --wait`
- 迁移：`uv run alembic -c backend/alembic.ini upgrade head`
- 生成模拟数据：`uv run python -m simulator`（会覆盖已有业务数据）
- 后端：`uv run uvicorn app.main:app --app-dir backend --port 8000`
- 前端：在 `frontend` 目录运行 `pnpm dev`、`pnpm lint`、`pnpm build`
- 检查：`uv run python scripts/check.py`
- 后端测试：`uv run pytest`
- 端到端测试：在 `frontend` 目录运行 `pnpm build && pnpm test:e2e`
- 生成接口类型：`uv run python scripts/gen_api.py`
- 安装提交前检查：`uvx pre-commit@4.7.0 install`

写完代码后自动运行检查和测试，不要等提醒。lint 和类型检查包含在 `scripts/check.py` 里。

## 目录

- `backend/app/api`：接口层
- `backend/app/agent`：LangGraph 编排
- `backend/app/modules`：业务模块
- `backend/app/infra`：数据库、模型和时钟的具体实现
- `backend/app/core`：公共类型，以及模型和时钟接口
- `frontend/src/features`：页面
- `frontend/src/api`：接口调用，`generated` 由脚本生成，不手改
- `frontend/e2e`：端到端测试
- `simulator`：模拟数据
- `docs/specs`：任务卡
- `docs/architecture.md`：实际架构和接口约定

## 硬性规则

- 回复和注释使用中文。
- 报告里的数字只能来自查询结果。
- 分析查询只走语义层和只读账号。
- 业务模块不导入 FastAPI、LangGraph、LangChain 和模型 SDK。
- 依赖方向：`main` → `api` → `agent` / `modules`；`infra` 实现接口；`modules` → `core`。同层业务模块互不导入。
- 不为单一实现新建抽象。写工具函数前先搜索已有实现。
- 不得为通过检查而删除测试、放宽断言或添加忽略注释。
- 新增依赖前先说明理由。调用库 API 前先查当前文档。
- 仓库不放公司代码、密钥和个人信息。提交使用 GitHub noreply 邮箱。
- 改动已有测试期望值、门禁配置或 CI 时，在提交说明里单独写明原因。CI 的 `guard` 会拦截，由作者加 `gate-change-approved` 标签放行。

## 当前任务

只做 `docs/plan.md` 里尚未完成的下一步。任务结束时更新 `docs/progress.md`。
