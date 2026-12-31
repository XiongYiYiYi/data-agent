# 任务卡：回归发布

## 目标

批准草稿后自动开 PR、在独立数据库上跑回归、合并或关闭；支持重试、转人工、回滚，发布后立即生效并记录版本。

## 不做什么

不做页面和闭环评测，不新增 CI 工作流，不向真实 GitHub 仓库发布。

## 新增依赖

无。

## 方案

- `app.releases` 记录每次发布和回滚，`app.runs.config_version` 记录执行所用版本。
- `modules/feedback/releases.py` 编排流程，`gate.py` 负责回归题文件和门禁判定。
- `infra/release_git.py`、`infra/release_github.py` 实现两种通道，`infra/release_gate.py` 经 `backend/release_gate.py` 启动 `evals/gate.py` 子进程，产品代码不直接引用评测模块。
- 新增回归题写入 `modules/semantic/definitions/fixed.yaml`。上线方案见 `docs/improve-release.md`。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 批准且回归通过 | 合并，案例已修复，问答立即使用新配置并记录版本 |
| 回归未通过 | 关闭 PR，失败次数加一，自动重新起草；第二次转人工 |
| 通道或回归环境出错 | 草稿回到待审批，不计次数 |
| 已有发布在进行 | 409 |
| 回滚 | 只撤销该变更和它的回归题，案例转人工 |
| 重启 | 读取已发布配置，中断的发布收尾 |
| 真实回归 | 在临时库运行，演示数据不变 |

## 测试

`backend/tests/unit/test_release_channels.py`、`backend/tests/integration/test_releases.py`。
