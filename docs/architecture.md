# 架构

记录当前已实现的结构和接口约定。整体方案见 `docs/plan.md`。

## 后端

- `main.py` 组装数据库、模型、假时钟和检查点连接池。
- `api` 负责身份、请求清洗、校验和事件落库。
- `agent` 定义验证图（`ingest` → `clarify` → `finish`），封装 `ag-ui-langgraph` 的事件转换；另有问答图 `ask.py`，见“问答流程”。
- `modules/identity` 负责登录会话和数据范围；`modules/runtime` 负责会话归属、会话锁和历史存取；`modules/semantic` 见下节；`retrieval` 负责召回，`analysis` 负责意图解析和追问合并，`report` 负责结论填充和数字校验。其余业务模块只有空目录。
- `infra` 放具体实现，`core` 放模型、时钟接口和内容块结构。

数据库分四个 schema：`biz`、`app`、`eval`、`checkpoint`。`checkpoint` 里的表由 LangGraph 启动时创建，Alembic 忽略。表设计见 `docs/data-model.md`。

`simulator` 独立于后端，负责生成 `biz` 业务数据和 `eval.ground_truth` 真值，并初始化 `app.clock`。说明见 `simulator/README.md`。

## 语义层

`modules/semantic/definitions` 下的 YAML 定义指标、维度和查询模板。调用入口是 `SemanticService.run(query, scope)`，`render_template` 只负责把模板参数变成同样的查询描述。

1. 先检查数据范围。区域范围下请求其他区域或按区域拆分，抛出 `ScopeError`，调用方应直接拒答；未指定区域时自动限定为本区域。
2. 再校验指标、维度、筛选值、排序和时间范围。出错抛出 `QueryError`，`code` 供程序判断，`message` 可交给模型修正。
3. 每张事实表各自聚合后全外连接，缺失的加总指标记 0，分母为 0 的比率指标为空。SQL 片段只来自 YAML，筛选值和日期一律绑定参数。
4. 查询在只读事务中执行。结果带实际时间范围、筛选条件、SQL 和是否截断。

约定：

- 时间范围首尾都包含，最长 366 天，最晚到昨天。相对日期按时钟的北京时间换算。
- 对比期是紧邻的等长区间，每个指标多出 `__previous` 和 `__change` 两列。`ratio` 类指标的变化是差值，其余是相对变化。按时间拆分时，对比期的日期先平移到本期再分桶，两期每个桶覆盖相同天数。只在对比期出现的分组也会返回，本期加总指标记 0。
- 只按时间拆分时补齐没有数据的时间桶。没有数据的日期一律按 0 处理，包括早于数据起点的日期。
- 默认返回 100 行，最多 500 行。未指定排序的时间趋势被截断时保留最近的数据。
- 同名商品的名称后附编号，例如 `空气炸锅 (#1)`。
- `main` 组装 `ScopedQueries`，这是按身份取只读连接和 `Scope` 的唯一入口，相对日期以 `app.clock` 为准。`agent/recorded_query.py` 在执行查询时写入日志。

## 问答流程

`POST /api/ask` 的请求、事件、鉴权、会话锁和落库方式与 `/api/agui` 相同，暂不接受 `resume`。执行记录登记失败时返回 503。

1. `recall`：区域账号的问题涉及总部、全国或其他区域时直接拒答。随后用同义词词典做最长匹配，召回指标和模板。问题与模板触发问法完全一致时直接执行模板。
2. `parse`：一次模型调用得到意图和查询参数，召回模板的触发问法作为少样本示例。
3. `execute`：经 `recorded_query` 执行。`ScopeError` 直接拒答；`QueryError` 和格式错误进入 `repair`，合计最多修正两次，仍失败则拒答。
4. `conclude`：模型只写带占位符的草稿，如 `{{0.gmv}}`，代码填入查询结果。草稿自带数字或引用无效时不展示结论。

- 身份、`RunRecorder` 和中间结果放在 LangGraph 运行上下文，图状态只有问题和路由，不对外发送状态快照。
- 追问：最近一次成功的查询存在 `app.threads.last_query`。模型声明 `follow_up` 后只给修改的字段，由代码合并。筛选按维度替换，值为 `null` 表示去掉。
- 内容块依次为 `notice`（早于数据起点）、`table`、`evidence`、`conclusion` 或 `error`，`extra` 带 `runId` 和 `queryId`。拒答为 `rejection`，歧义为 `clarification`（日志记为 `rejected`，意图 `clarify`）。
- 拒答和澄清的说明含数字时换成固定文案。
- 单次执行限制步数、时间和成本。成本在每次模型调用前检查，因此可能超出一次调用的费用。超限或模型不可用时返回 `error` 块，执行记为 `failed`。
- 模型客户端在 `infra/model.py`，对超时、429 和 5xx 有限重试。只有 `MODEL_PROVIDER=openai` 才启用真实模型。成本按配置单价估算，默认取高峰价。
- 真实模型冒烟：`PYTHONPATH=backend uv run python -m evals.smoke --save`，案例和结果在 `backend/evals`。

## 登录与权限

- 登录页在 `/login`。`POST /api/auth/demo` 一键登录演示账号，`POST /api/auth/admin` 用密码登录管理员，`POST /api/auth/logout` 退出。`/api/test-identity` 是演示登录的兼容路径。
- 会话令牌放在 HttpOnly Cookie，库里只存摘要，有效期 12 小时，按真实时间计算。切换账号会作废旧令牌。
- 管理员由 `ADMIN_PASSWORD` 启用，启动时写入 scrypt 摘要。未配置则停用，更换密码会作废已有会话。单进程 5 分钟内最多失败 10 次。
- `app.threads.scope` 记录会话创建时的数据范围，读写都要求它不超出当前权限。管理员可读他人会话，不能写入。
- `DATABASE_URL` 是迁移账号。运行时用 `app_rw` 访问应用数据和检查点，用 `ro_hq` 和四个区域角色只读访问业务数据。角色口令由 `DB_ROLE_SECRET` 派生（只有本机开发库的默认账号可以省略），更换后运行 `PYTHONPATH=backend uv run python -m app.infra.rotate_db_passwords`。
- 业务表强制开启行级安全，没有策略的角色读不到数据。区域角色只能读 `biz.products` 除成本外的列。

## 执行日志

`modules/runtime/runlog.py` 负责写入和读取。

- `app.runs` 每次执行一行，编号由服务端生成，客户端的 `runId` 另存在 `client_run_id` 供关联。状态有 `running`、`succeeded`、`interrupted`、`rejected`、`forbidden`、`invalid`、`failed`、`cancelled`，拒答和无权限必须写原因。时间取真实时间，代码版本取 `CODE_VERSION` 或本地提交号。
- `app.run_events` 记录步骤、模型调用、工具调用和查询。异常只记类型。
- `app.query_results` 保存实际生效的查询条件、SQL 和结果，小数存为字符串。`data_as_of` 是业务时钟的前一天，`semantic_version` 是定义文件的摘要。
- 子表用复合外键继承所属执行的 `scope`。
- 日志每次写入最多等 2 秒，写失败不影响执行；查询结果写失败则查询失败，保证交付的数字都有据可查。进程异常退出或收尾写入失败留下的运行中记录，在该会话下次执行时记为失败。
- 读取接口：`GET /api/runs`（`page`、`page_size`、`status`、`thread_id`、`client_run_id`）、`GET /api/runs/{run_id}`、`GET /api/query-results/{query_id}`。普通账号只看本人，管理员看全部，且记录范围不能超出当前权限。

## 前端

`src/App.tsx` 挂载路由和查询缓存，`src/features/verify` 是验证页，`src/api` 是接口调用和由 OpenAPI 生成的类型。依赖方向为入口 → 功能模块 → 接口层。`src/features/prototype` 是挂在 `/prototype` 的问数原型，只用前端假数据，按路由懒加载。

## 一次运行

1. 浏览器 `POST /api/agui`，身份取自服务端登录会话。
2. 后端只取 `threadId`、`runId`、最后一条用户消息和 `resume`，其余字段丢弃。
3. 校验会话归属，用 PostgreSQL 咨询锁保证同一会话只有一个运行。持锁使用独立连接池，单进程最多同时 10 个运行，超出返回 429。
4. 内容块先写入 `app.content_blocks`，再以 `CUSTOM`（`name = content_block`）推送。`seq` 是递增序号，`turnId` 是发起该轮的用户消息号，内容块编号在同一会话内唯一。
5. 对外只放行运行、步骤、内容块和裁剪后的状态快照。不转发 `MESSAGES_SNAPSHOT`，历史以 `GET /api/threads/{thread_id}` 为准。
6. 前端用 `fromAgUiMessages` 按轮次还原历史，运行结束或中断后刷新侧栏。

编号限 128 个字符（字母、数字和 `_.:-`），消息限 2000 字，请求体限 256 KB。重复的消息号返回 409，首版不支持编辑和重新生成。

## 澄清恢复接口

暂停时，`RUN_FINISHED.outcome` 为 `{"type": "interrupt", "interrupts": [{"id", "reason", "message", "responseSchema"}]}`，同一份中断也出现在会话接口的 `interrupt` 字段。

恢复仍走 `POST /api/agui`：

```json
{
  "threadId": "t1",
  "runId": "r2",
  "messages": [],
  "resume": [{"interruptId": "i1", "status": "resolved", "payload": {"metric": "GMV"}}]
}
```

- `status` 为 `resolved` 或 `cancelled`。`payload.metric` 可省略，省略时使用默认指标。
- 会话不存在或不属于当前用户返回 403；没有待处理中断或编号不匹配返回 409。
- 有待处理中断时不能发起新提问，返回 409。
- 只有运行成功结束才清除中断；失败时返回 `RUN_ERROR`，中断保留，可再次恢复。
- 不接受 `forwardedProps.command.resume`。

## 任务确认接口（约定，尚未实现）

行动确认走独立的任务接口，不占用分析流程的中断。

- `POST /api/tasks/{task_id}/confirm`：待确认 → 执行中，同一事务写入干预事件。
- `POST /api/tasks/{task_id}/reject`：待确认 → 已驳回，不产生干预事件。
- 请求体 `{"version": 3, "reason": "可选说明"}`，请求头带 `Idempotency-Key`。
- 响应 200，返回更新后的任务。
- 身份取自登录态；无权操作或不存在返回 403，版本冲突或状态不允许返回 409。相同幂等键重复提交返回首次结果。

## 防造假门禁

`scripts/guard.py` 在 PR 上检查：已有测试被修改或删除，门禁配置或 CI 被改动。命中时 `Guard / guard` 失败。仓库所有者核对后给 PR 加标签 `gate-change-approved` 放行。放行只对当前提交有效，再推送后要去掉标签重新添加。新增测试和首次创建门禁文件不拦截。需要在分支保护里把 `guard` 设为必需检查才能阻止合并。

`guard.yml` 由 `pull_request_target` 触发，工作流和脚本都取自默认分支，只检出基线代码，PR 内容仅作为 git 对象读取。GitHub 默认在公开仓库拦截该事件，需由作者在 Settings → Actions → Policies 新建策略，只针对 `.github/workflows/guard.yml` 允许 `pull_request_target`。

任意目录下新增或改动可能影响测试和检查的配置文件（如 `conftest.py`、`pytest.toml`、`ruff.toml`、ESLint 和 Playwright 配置）也会被拦截。

guard 只覆盖常见改动，是给作者的提醒，无法穷举绕过方式。例如以作者账号运行的 Agent 可以自己加标签，也可以通过改依赖或业务代码影响检查。最终由作者审阅把关。
