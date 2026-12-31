# 任务卡：变更草稿

## 目标

为标成缺同义词或缺查询模板的失败案例起草结构化变更，经代码校验、以提问人身份试跑后由管理员审批。新增的同义词和模板要真正影响问答。

## 不做什么

不创建 PR、不跑回归、不做页面。本任务里批准后的草稿停在 `approved`。

## 新增依赖

无。

## 方案

- 增量配置放在 `modules/semantic/definitions/additions.yaml`，由 `modules/semantic/additions.py` 叠加到基础定义上。`load_catalog()` 仍只返回基础定义。
- `AskAgent.current()` 为每份生效配置建一个实例，进行中的执行不受切换影响。命中新增的叫法或模板关键词时，提示词里多一段已确认的配置；没有命中时提示词不变。
- `AskAgent.trial()` 用内存检查点和 `TrialRecorder` 跑问答流程，不写库。
- `modules/feedback/` 下 `drafting.py` 起草，`checks.py` 校验和拦截个人信息，`trial.py` 把试跑结果转成回归期望，`drafts.py` 管理状态。
- 提问含个人信息时草稿保留在待审批，`privacy` 标出问题，批准返回 422，改写后才能批准。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 标注缺同义词或模板 | 生成草稿，含变更前后的试跑结果 |
| 区域账号的案例 | 试跑只查该区域 |
| 多余字段、冲突、试跑没用上变更 | 草稿为 `invalid` |
| 提问含手机号等个人信息 | 不能批准，改写并重新试跑后可以 |
| 试跑后配置变化 | 批准返回 409，重新试跑后可以 |
| 生效配置里有新增同义词或模板 | 问答和指标字典使用新配置 |

## 测试

`backend/tests/unit/test_improve_checks.py`、`backend/tests/integration/test_change_drafts.py`。
