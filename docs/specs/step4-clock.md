# 任务卡：行动闭环规格和时钟推进

## 目标

写出 `docs/action-spec.md` 和手算例子，实现管理员推进业务时钟：模拟器按天追加数据，推进后自动巡检。

## 不做什么

不实现任务、干预事件、效果验证和页面。不改变默认生成的模拟数据。

## 新增依赖

无。

## 方案

- `simulator/generate.py` 增加可选的续写参数，`simulator/extend.py` 从头重放生成过程并只写入新增的行。
- `eval.sim_runs` 在灌数时记录生成参数；旧库从已有数据反推并核对。
- `modules/runtime/advance.py` 用咨询锁串行推进。先在 `app.clock_advances` 登记，再用 `biz_writer` 幂等追加，最后在一个事务里推进时钟。
- `GET /api/clock`、`POST /api/clock/advance`，仅管理员。后端镜像带上 `simulator`。

## 输入和期望输出

| 输入 | 期望输出 |
| --- | --- |
| 管理员推进 2 天 | 时钟后移 2 天，新增 2 天数据，旧数据不变，自动巡检新窗口 |
| 总部或区域账号 | 403 |
| 0 天、15 天或缺少幂等键 | 422 |
| 同键同参数 | 返回首次结果，不再推进 |
| 同键不同参数、累计超过 60 天 | 409 |
| 并发推进 | 依次执行，累计天数正确 |
| 写入数据后中断 | 启动或下次推进时补完，不重复写入 |
| 分两次推进与一次推进 | 数据相同 |
| 重新灌数 | 累计天数清零 |

## 测试

`backend/tests/unit/test_action_examples.py`、`backend/tests/unit/test_clock_advance.py`、`backend/tests/integration/test_clock_advance.py`。
