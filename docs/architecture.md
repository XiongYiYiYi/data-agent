# 架构

记录当前已实现的结构和接口约定。整体方案见 `docs/plan.md`。

## 后端

- `main.py` 组装数据库、模型、假时钟和检查点连接池。
- `api` 负责身份、请求清洗、参数校验和 SSE 编码。
- `agent` 定义验证图（`ingest` → `clarify` → `finish`），封装 `ag-ui-langgraph` 的事件转换；另有问答图 `ask.py`，见“问答流程”。`turns.py` 编排一轮运行：归属校验、会话锁、执行日志、后台执行、落库和停机等待。
- `modules/identity` 负责登录会话和数据范围；`modules/runtime` 负责会话归属、会话锁、历史存取和后台任务队列；`modules/semantic` 见下节；`retrieval` 负责召回，`analysis` 负责意图解析、追问合并、澄清候选、巡检和检测，`report` 负责生成和校验结论、决定图表和追问建议，`feedback` 负责赞踩。其余业务模块只有空目录。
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

`POST /api/ask` 的请求、事件、鉴权、会话锁和恢复格式与 `/api/agui` 相同。执行记录登记失败时返回 503。

1. `recall`：区域账号的问题涉及总部、全国或其他区域时直接拒答。随后用同义词词典做最长匹配，召回指标和模板。问题与模板触发问法完全一致时直接执行模板。
2. `parse`：一次模型调用得到意图和查询参数，召回模板的触发问法作为少样本示例。
3. `clarify`：无法判断指标时暂停。模型给出候选指标和已确定的其他条件，代码只保留存在且与这些条件相容的指标，最多 5 个，不足 2 个时补常用指标。该节点只做中断。
4. `apply`：恢复后用当前身份重新检查范围，把选定的指标填回查询。相对日期在暂停时固定为实际日期。缺少时间或条件无效时带着该指标和已知条件重新解析，之后的查询一律只用这个指标。
5. `execute`：经 `recorded_query` 执行。`ScopeError` 直接拒答；`QueryError` 和格式错误进入 `repair`，合计最多修正两次，仍失败则拒答。
6. `conclude`：`modules/report/facts.py` 从查询结果生成要点，包括数值、最高、最低、环比增降幅最大和趋势。要点较多时由模型挑选编号和顺序，挑选无效则用默认要点。`check_fact` 再独立核对对象、指标、数值的对应关系和比较说法，不通过时隐藏结论。
7. `deliver`：把本轮结果写进图状态，随后落库。

- 趋势只用于按时间拆分的连续序列，要求首尾方向与前后两半的均值方向一致，且两半之差不小于均值的 5% 和全距的 30%，否则记为无明显趋势。
- 比较时排除早于数据起点的周期，累加类指标还排除不完整的周和月，单独列出这些周期时注明数据不完整。环比排名还排除对比周期早于数据起点的行。
- 按某指标取前几名时不给出被截断一端的极值；被截掉的行与首位并列时也不给出极值。
- 身份、`RunRecorder` 和中间结果放在 LangGraph 运行上下文。图状态只有问题、轮次、路由、澄清条件和待交付结果，不对外发送状态快照。
- 追问：最近一次成功的查询存在 `app.threads.last_query`。模型声明 `follow_up` 后只给修改的字段，由代码合并。筛选按维度替换，值为 `null` 表示去掉。从其他维度改看时间趋势且未指定排序时，丢弃原来的排序。
- 内容块依次为 `notice`（早于数据起点）、`table`、`evidence`、`conclusion` 或 `error`，`extra` 带 `runId` 和 `queryId`，整轮落库后一起推送。拒答为 `rejection`。
- 拒答和澄清的说明含数字时换成固定文案。
- 单次执行限制步数、时间和成本。成本在每次模型调用前检查，因此可能超出一次调用的费用。超限或模型不可用时返回 `error` 块，执行记为 `failed`，原因记为 `max_steps`、`timeout`、`max_cost` 或 `model_error`。
- 模型客户端在 `infra/model.py`，对超时、429 和 5xx 有限重试。只有 `MODEL_PROVIDER=openai` 才启用真实模型。成本按配置单价估算，默认取高峰价。
- 默认的假模型是 `infra/demo_model.py`，按规则应答常见问法。问题含“慢速演示”时等待 20 秒，含“故障演示”时报模型错误，归因问题含“复核失败演示”时给出无法通过校验的推理。云端环境有 `DEEPSEEK_API_KEY` 时，`.cursor/start.sh` 只给它启动的开发后端设置 `MODEL_PROVIDER=openai`。
- 真实模型冒烟：`PYTHONPATH=backend uv run python -m evals.smoke --save`，案例和结果在 `backend/evals`。
- 回归集评测：`PYTHONPATH=backend uv run python -m evals.runner`。题目在 `backend/evals/regression.yaml`，标准答案由 `oracle.py` 用独立 SQL 按被测用户的只读身份计算，结果和失败分析在 `backend/evals/results`。规则见 `docs/specs/step2-regression.md`。
- 基线对比：`PYTHONPATH=backend uv run python -m evals.compare`。`baseline.py` 让同一模型直接生成 SQL，`values.py` 对双方按结果数值判定，结果在 `backend/evals/results/compare*`。基线只存在于评测代码中。问数切片概览见 `docs/ask-overview.md`。

### 澄清与检查点

- 暂停时输出 `clarification` 块，`extra.options` 为 `[{key, name}]`，`extra.interruptId` 是中断编号。`responseSchema.properties.metric.oneOf` 给出同样的候选项。日志记为 `interrupted`。
- 恢复时 `payload.metric` 必须是候选项的 `key`。服务端重新校验登录、会话归属、数据范围是否与暂停时一致（否则 403），以及该值在候选项中且仍然可用（否则 422）。
- 取消时写入 `notice` 块（`code` 为 `cancelled`），`RUN_FINISHED.outcome.type` 为 `cancelled`。
- 恢复途中失败，或没有查出结果就被拒答（`code` 为 `no_result`）时，返回 `RUN_ERROR`（已知原因带 `code`），不写内容块，中断保留。恢复后判定无权限则结束本轮。
- 待恢复的中断以 `app.interrupts` 为准，`payload.internal` 保存检查点编号、数据范围、候选项和查询条件，不对外返回。问答图的检查点使用 `ask/{thread_id}`。
- 每次恢复都从暂停时的检查点开始，选择经运行上下文传入，失败后重试采用新的选择。
- 内容块、中断状态和 `last_query` 在一个事务里写入，只有结果落库才清除中断。
- 每次运行前，以及本人在上次执行失败后读取会话时对账：新提问的结果已写进检查点但没落库时补写；业务库没有中断时丢弃残留检查点。恢复后的结果没落库时，用同一选择重试会直接补写，换选择则重新执行。检查点丢失时写入 `error` 块（`code` 为 `expired`），清除中断并返回 409。
- 两个入口不能互相恢复对方的中断，返回 409。

## 工作台接口

- `GET /api/threads`（`page`、`page_size`）：本人的问答会话，按最近一次执行时间倒序，标题取第一条消息。管理员也只列本人的会话。
- `GET /api/threads/{thread_id}/turns`：最近 200 次执行的状态、原因、耗时、步骤和评价，读取权限与会话相同。
- `POST /api/threads/{thread_id}/stop`：只有本人可调用。取消正在运行的问答图并等它收尾，写入 `notice` 块（`code` 为 `stopped`），执行记为 `cancelled`。恢复途中停止同样结束本轮。结果已开始落库时不再生效。`stopped` 表示是否发出了停止请求。
- `PUT /api/runs/{run_id}/feedback`：`{"rating": "up" | "down" | null, "comment": "可选"}`，`null` 表示撤销。只有本人可评价 `succeeded` 或 `invalid` 的执行，存在 `app.feedback`。
- `table` 块的 `extra.chart` 为 `{type, title, x, series, compare}` 或空，`conclusion` 块的 `extra.suggestions` 是追问建议，都由 `modules/report/present.py` 生成。

## 指标字典

`GET /api/metrics` 由 `modules/semantic/dictionary.py` 从语义层定义生成，返回口径版本、指标（定义、单位、公式、同义词、可拆维度）和维度说明及定义里写死的取值名称。公式和可拆维度取自 `Catalog.formula` 与 `Catalog.allowed_dimensions`。所有已登录账号看到相同内容，不查业务数据，不返回 SQL 片段。区域账号的查询限制仍由查询时的范围检查执行。

## 登录与权限

- 登录页在 `/login`，登录成功后进入 `/ask`。`POST /api/auth/demo` 一键登录演示账号，`POST /api/auth/admin` 用密码登录管理员，`POST /api/auth/logout` 退出。`/api/test-identity` 是演示登录的兼容路径。
- 会话令牌放在 HttpOnly Cookie，库里只存摘要，有效期 12 小时，按真实时间计算。切换账号会作废旧令牌。
- 管理员由 `ADMIN_PASSWORD` 启用，启动时写入 scrypt 摘要。未配置则停用，更换密码会作废已有会话。单进程按来源地址 5 分钟内最多失败 10 次。
- `DEMO_PROTECT=true` 时，演示登录会为每次登录创建独立访客账号，登录页仍只列出模板账号。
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
- 读取接口：`GET /api/runs`（`page`、`page_size`、`status`、`thread_id`、`client_run_id`、`flow`）、`GET /api/runs/{run_id}`、`GET /api/query-results/{query_id}`。普通账号只看本人，管理员看全部，且记录范围不能超出当前权限。`flow=ask` 只列提示词版本以 `ask-` 开头的问答执行。

## 后台任务与巡检

- `modules/runtime/jobs.py` 用 `app.jobs` 实现任务队列，处理器由 `main` 注册。每个任务记录 `initiator_id` 和 `scope`。
- 领取用 `FOR UPDATE SKIP LOCKED`，租约 60 秒，执行期间每 20 秒续租。每次领取生成新令牌，失去租约的执行者不能写回结果。租约过期的任务可被接手。
- 失败后按 5 秒、10 秒退避重试，默认最多 3 次，单次最长 300 秒。`PermanentJobError` 不重试。`last_error` 只记异常类型。停机时把执行中的任务放回队列，不计次数。
- `dedupe_key` 永久去重，失败的任务除外。`exclusive` 保证同类任务同时只有一个未完成；巡检以时钟版本区分，旧版本的未完成任务在新任务入队时作废。
- 执行循环在后端进程内逐个执行任务，首次有任务时才启动。
- `modules/analysis/patrol.py` 负责巡检。`PATROL_ON_STARTUP=true` 时启动后登记一次自动巡检，发起人 `system`，范围 `all`，按业务日期和时钟版本去重。该开关默认关闭，`.cursor/start.sh` 和 `backend/Dockerfile` 已开启。
- 巡检按任务的 `scope` 构造查询身份，经 `ScopedQueries` 取数。执行前发现时钟版本已变则直接失败。
- `POST /api/patrols` 手动重跑，返回 202 和 `{created, patrol}`；`GET /api/patrols/latest` 返回最近一次巡检。两者仅管理员可用，业务时钟未初始化时重跑返回 409。
- `app.anomalies` 每个触发项一行，`event_id` 相同的属于同一事件，`anomaly_date` 是窗口最后一天。`app.tasks` 用复合外键保证与异常同区域，见“行动任务接口”。

## 检测

规则见 `docs/attribution-spec.md`。

- `modules/analysis/baseline.py` 计算基期和剔除日。`detection.py` 判定阈值并合并事件，阈值和登记的已知异常日在 `detection.yaml`，配置变化后下次启动会重新自动巡检。比较使用分数运算，避免舍入影响边界。
- `anomaly_store.py` 按区域经 `ScopedQueries` 读取 35 天的逐日 GMV 和退款金额，按对象分批，保证单次不超过 500 行。区域 GMV 由各渠道相加。
- 写入在 `JobQueue.holding` 的事务里进行，同时核对租约和时钟版本。同一窗口重跑时沿用原有编号，删除不再成立且没有关联任务的记录。
- `object_id`：区域和渠道存编号，商品存语义层使用的名称。事件影响金额可由触发项重新算出，不单独存储。
- 巡检结果包含检查对象数、事件数、触发项数和被跳过的对象。`cause` 由自动归因填写，见“取证”。
- 模拟器重新灌数时清空 `app.anomalies` 和 `app.tasks`。

## 拆解

- `modules/analysis/decompose.py` 是纯计算：GMV 用 LMDI 加法分解，比率用中点权重法。比率的主维度排在维度列表首位；某组一期分母为 0 时，计算用替代值，对外该期比率为空。
- `modules/analysis/attribution.py` 中，`parse_request` 把查询描述形式的条件转成归因请求；`open_dataset` 校验筛选值，合并配置登记的异常日和调用方传入的已记录异常，按区域确定基期；`analyze` 取数并给出拆解或数据不足的说明。
- `Dataset` 按（区域，维度）缓存两期合计。基期里权重相同的连续日期合并成一次聚合查询，段数过多时改为按天分段取数，再在内存里加权。基期相同的区域共用查询。
- `Source` 绑定查询身份，可替换执行函数，供编排层记录查询。

## 取证

- `modules/semantic/evidence.py` 定义取证用的固定查询，经 `ScopedQueries.evidence` 以当前身份执行，不开放为问数指标，不读成本。每次查询都记入 `app.query_results`，`query_spec.evidence` 标明类型。
- `modules/analysis/evidence.py` 用分数运算判定最低证据条件。`gather.py` 的 `Investigator` 每次调用一个工具，最多返回 3 个对象，满足条件的在前。工具参数只用来挑选本次范围内的对象，事实和贡献仍按证据对象与分析范围的交集计算，无效参数按未指定处理。
- `agent/attribution.py` 的 `Attributor` 编排拆解、假设、取证、推断、校验和复核。模型只选择工具、主因和证据编号，假设状态以代码判定为准。还没有可用证据时，即使模型想停下或给出无效选择，也按假设顺序查完其余工具。只查了局部对象不能排除一类原因。
- 推理说明里的事实用占位符引用，由 `modules/report/attribution.py` 填入；模型自己写的数字会让校验失败。
- 质量反馈原文只取每条证据最常见的 3 条，去掉控制字符和标记符号并截断到 40 字，放在 `untrusted_feedback` 字段交给模型，不进入回答。反馈类型只认固定映射。
- 上限由 `ATTRIBUTION_MAX_STEPS`（最多 6）、`ATTRIBUTION_TIMEOUT_SECONDS`、`ATTRIBUTION_MAX_COST` 配置。步数用完后用已有证据推断；时间和成本超限与问数一样中止。问答入口的成本包含解析问题的费用。
- `/api/ask`：`parse` 输出 `attribution` 意图后进入 `attribute` 和 `investigate`。`attribute` 在取分析指标前推送 `CUSTOM` 事件 `attribution_basis`，内容与随后落库的 `evidence` 块相同。内容块依次为 `evidence`（多出 `baseline`）、`table`、`conclusion` 或 `error`，后者的 `extra.attribution` 包含状态（`ok`、`unknown`、`insufficient`、`invalid`）、主因、拆解、证据、假设和调用记录。`last_query` 带 `attribution` 标记。
- 巡检保存检测结果后，经 `PatrolAnalyst` 逐个归因主触发项并写入 `cause` 和 `evidence`。每个事件一条执行记录，会话为 `patrol-{job_id}`，提示词版本以 `patrol-` 开头，不出现在问答会话列表。失败时 `cause` 为空，`evidence.status` 为 `failed` 或 `invalid`。同一任务中断后恢复时跳过已完成的归因。
- 问数回归评测中若某题误入归因流程，仍核对范围和每次指标查询的数值，结果记为处理方式不对。

## 复核

- 推断依次经过数字校验、最低证据条件检查和复核。复核在 `Investigation.review` 中由同一模型单独调用，输入只有指标口径、拆解结果、主因、所引证据、推理说明及其中数值的归属；只有 `verdict` 为 `pass` 才算通过，输出无效时再问一次，仍无效直接判为复核失败。原因未确认不复核。
- 任一环节不通过时最多重试一次：带上失败原因，可用剩余步数补充取证，再重新推断。重试途中超时、超出成本或模型出错也按复核失败处理，重试比整体截止时间早 2 秒结束。日志事件为 `review_cause`、`review` 和 `retry_infer`。
- 仍不通过时状态为 `invalid`，`extra.attribution` 只保留拆解结果和固定的失败说明，证据、假设和调用记录为空。`retried` 表示是否重试过。

## 归因页面

- `GET /api/anomalies` 返回当前身份可见的事件、检测规则和巡检概况（`last` 为最近完成的一次，`latest` 为更新的进行中或失败的一次），不含发起人和其他区域的统计。
- `GET /api/anomalies/{event_id}` 返回事件和保存的归因结果。不存在和无权查看都返回 404，结果里不带巡检的执行和查询编号。
- `GET /api/attribution/options` 返回按条件发起归因时可选的指标、日期和范围。
- 固定问法 `归因分析：GMV｜2026-12-23 至 2026-12-29｜区域=华南` 在 `recall` 节点由代码解析后直接进入 `attribute`，范围检查和条件校验不变。
- 归因结果增加 `trace`、`maxSteps`、`problem`，证据增加 `details`、`table`，`baseline` 增加 `samples`。巡检保存的结果带 `basis`。
- 前端 `/anomalies/:eventId?` 与归因卡片都在 `features/workbench`。`scripts/e2e_server.py` 为端到端测试提供独立环境。

## 归因评测

`PYTHONPATH=backend uv run python -m evals.attribution --official` 用预留种子运行正式评测。`evals/attribution.py` 负责出题、校验、判分和报告，`evals/attr_baseline.py` 让同一模型多轮编写 SQL 并判断原因，只存在于评测代码中。两期值由 `oracle.py` 独立核对。结果在 `backend/evals/results/attribution*`，规则见 `docs/specs/step3-eval.md`。

## 评测报告

- `modules/report/evaluation.py` 在启动时读取 `backend/evals/results` 及其下一级目录中的 `attribution.json`、`compare.json`、`regression.json`、`effects.json` 和 `improve.json`，可用 `EVAL_RESULTS_DIR` 改目录。轮次编号为类型，子目录里的为 `类型.目录名`。无法解析、未跑完、只跑子集或属于调试的结果略过并计数，中断的进度文件不读。归因的越权和数字错误含无异常探测。
- `GET /api/evaluations` 返回按时间排序的各轮汇总，所有登录账号可读，不含题目。
- `GET /api/evaluations/{run_id}/cases` 返回逐题明细。非管理员一律 403，轮次不存在 404。
- 前端 `src/features/evals` 挂在 `/evals`，方式与指标字典相同。趋势只画同类评测的真实运行。归因切片概览见 `docs/attribution-overview.md`。
- `modules/report/improve_eval.py` 解析 `improve.json`，只收正式结果。汇总在 `GET /api/evaluations` 的 `improve`，明细在 `GET /api/evaluations/{run_id}/improve`，权限同其他评测明细。

## 时钟推进

规则见 `docs/action-spec.md`。

- `GET /api/clock` 返回业务日期、已推进和剩余天数、最晚日期和推进记录。`POST /api/clock/advance` 接收 `{"days": n}` 和请求头 `Idempotency-Key`。两者仅管理员可用；天数不合法返回 422，超出累计上限、幂等键冲突或数据无法追加返回 409。
- `modules/runtime/advance.py` 用咨询锁串行推进。先锁时钟行并在 `app.clock_advances` 登记 `pending`，再由 `infra/simulation.py` 调用 `simulator/extend.py` 追加数据，最后在一个事务里推进时钟、版本加一并标记完成。
- 追加使用 `biz_writer`，生成参数 `eval.sim_runs` 由 `eval_rw` 读写。追加按已有数据的最后一天判断，重复执行不会重复写入，并与重新灌数共用一把锁。中断留下的 `pending` 在后端启动或下次推进时补完。
- 推进后登记一次自动巡检，编号记在推进结果里。登记失败不影响已完成的推进，只要时钟没有再变，启动或下次推进时会补登记。
- 重新灌数时清空推进记录。

## 前端

`src/App.tsx` 挂载路由和查询缓存，`src/features/verify` 是验证页，`src/api` 是接口调用和由 OpenAPI 生成的类型。依赖方向为入口 → 功能模块 → 接口层。`src/features/prototype` 是挂在 `/prototype` 的问数原型，只用前端假数据，按路由懒加载。`src/features/prototype/attribution` 是挂在 `/prototype/attribution` 的归因原型。`src/features/prototype/actions` 是挂在 `/prototype/actions` 的行动闭环原型，复用归因原型的卡片组件。`src/features/prototype/improve` 是挂在 `/prototype/improve` 的改进中心原型。

`src/features/workbench` 是工作台，路由为 `/ask/:threadId?`，页面和图表都懒加载。它沿用 AG-UI 协议，但不使用 assistant-ui 运行时：事件流只提供步骤进度和归因开始前的口径预览，其余内容一律取自服务端。每次运行结束后，无论成败都重新读取会话；会话在运行而本页没有事件流时每秒轮询一次。失败原因取自执行记录，所以刷新前后一致。

`src/features/metrics` 是指标字典，路由为 `/metrics`。它与工作台共用顶部导航，由 `src/App.tsx` 组合，功能模块之间不互相导入。查看字典时工作台保持挂载，返回后仍是原来的会话。

`src/features/runs` 是执行记录页，路由为 `/runs/:runId?`，挂载方式与指标字典相同。页码和状态筛选放在地址参数里。可见范围完全由服务端决定，前端只按角色决定是否显示发起人。

`src/features/improve` 是改进中心，路由为 `/improve`，挂载方式与指标字典相同。仅管理员可用：导航入口只对管理员显示，普通账号直接访问时提示无权限，`/api/improve` 对非管理员返回 403。

## 一次运行

1. 浏览器 `POST /api/agui`，身份取自服务端登录会话。
2. 后端只取 `threadId`、`runId`、最后一条用户消息和 `resume`，其余字段丢弃。
3. 校验会话归属，用 PostgreSQL 咨询锁保证同一会话只有一个运行。持锁使用独立连接池，单进程最多同时 10 个运行，超出返回 429。
4. 内容块先写入 `app.content_blocks`，再以 `CUSTOM`（`name = content_block`）推送。`seq` 是递增序号，`turnId` 是发起该轮的用户消息号，内容块编号在同一会话内唯一。
5. 对外只放行运行、步骤、内容块和裁剪后的状态快照。不转发 `MESSAGES_SNAPSHOT`，历史以 `GET /api/threads/{thread_id}` 为准。
6. 运行在后台执行，客户端断开后仍会完成。结束时先写完日志、释放锁，再推送结束事件。停机时不再接收新运行，最多等待 50 秒，超时的运行被取消并记为失败。
7. 前端用 `fromAgUiMessages` 按轮次还原历史，运行结束或中断后刷新侧栏。

`GET /api/threads/{thread_id}` 另返回 `running`（会话是否正在运行）和 `lastRun`（最近一次执行的 `runId`、`clientRunId`、`turnId`、`status`、`reason`）。读取时先看 `running` 再读内容，因此 `running` 为 `false` 时内容不会落后于该次执行。

编号限 128 个字符（字母、数字和 `_.:-`），消息限 2000 字，请求体限 256 KB。重复的消息号返回 409，首版不支持编辑和重新生成。

## 澄清恢复接口

暂停时，`RUN_FINISHED.outcome` 为 `{"type": "interrupt", "interrupts": [{"id", "reason", "message", "responseSchema"}]}`，同一份中断也出现在会话接口的 `interrupt` 字段。

恢复走发起该轮的入口 `POST /api/ask` 或 `POST /api/agui`，问答流程的额外规则见“澄清与检查点”：

```json
{
  "threadId": "t1",
  "runId": "r2",
  "messages": [],
  "resume": [{"interruptId": "i1", "status": "resolved", "payload": {"metric": "GMV"}}]
}
```

- `status` 为 `resolved` 或 `cancelled`。验证流程的 `payload.metric` 可省略，省略时使用默认指标；问答流程必须填写。
- 会话不存在或不属于当前用户返回 403；没有待处理中断或编号不匹配返回 409。
- 有待处理中断时不能发起新提问，返回 409。
- 只有运行成功结束才清除中断；失败时返回 `RUN_ERROR`，中断保留，可再次恢复。
- 不接受 `forwardedProps.command.resume`。

## 行动任务接口

行动确认走独立的任务接口，不占用分析流程的中断。规则见 `docs/action-spec.md`。

- `modules/actions/rules.py` 是固定规则，`plan.py` 经 `ScopedQueries` 以当前身份计算异常起点和参数，`service.py` 负责读写。
- `GET /api/task-candidates?event_id=`、`?run_id=` 或 `?parent_id=` 预览候选；`POST /api/tasks` 接收 `{eventId | runId | parentId, evidenceId}`，返回 201。请求体不接受多余字段。
- `GET /api/tasks`（可按 `status` 筛选，最多 200 条，附时钟剩余天数）、`GET /api/tasks/{task_id}`。
- `POST /api/tasks/{task_id}/confirm`、`/reject` 接收 `{"version": 3, "reason": "可选说明"}`；`/archive` 接收 `{version, note}`，仅管理员。
- 写操作必须带请求头 `Idempotency-Key`。`app.task_requests` 按账号和幂等键保存首次成功的结果，同键不同请求返回 409。
- 身份取自登录态。无权访问或不存在返回 403；版本冲突、状态不允许、重复或无法创建返回 409 和 `{detail, taskId}`。
- 所有写操作先锁 `app.clock` 行，因此去重、幂等和时钟推进互相串行。有未完成的推进时不能确认。执行中转待验证在推进时钟的事务里完成。
- `app.tasks` 的 `object_id` 与异常表一致。`time_window` 是异常窗口，`detail` 存参数、精确的正常水平和原归因依据（跨区域归因的贡献占比不对区域账号展示），`history` 存时间线。来自工作台的任务 `anomaly_id` 为空，`runId` 只返回给创建人。
- 重新灌数时清空任务和幂等记录，并更新 `app.data_loads`；更早的归因结果不能再创建任务。

## 干预事件

- 确认任务时在同一事务写入 `app.intervention_events`，每个任务一条，含区域、对象、动作、参数（`quantity` 或 `budgetTarget`）和生效日。驳回不写。
- `simulator/extend.py` 追加数据时以 `biz_writer` 只读这张表，`simulator/intervene.py` 决定隐藏效果。效果规则见 `simulator/README.md`。
- 每个事件的真值在首次覆盖其生效日的推进中由 `eval_rw` 写入 `eval.intervention_truth`，先于业务数据提交，重复写入会被忽略。`app_rw` 和 `biz_writer` 无权读取。
- 重新灌数时清空干预事件和真值。

## 效果验证

- `modules/actions/effects.py` 用精确分数实现对照选择、双重差分和判定。`checker.py` 经 `ScopedQueries` 取数，按品类和商品分组查询 GMV 找出同品类商品。处理组沿用创建时保存的正常水平和剔除日。
- 推进时钟的后续步骤先调用 `TaskService.verify_due()`，以任务所在区域的只读身份验证到期任务，再登记巡检。验证失败不阻止巡检，但这次推进保持未完成，下次推进或后端启动时补做。
- 结果写入 `app.effect_checks`，每个任务一条，与转为已出结果在同一事务。`detail` 保存接口返回的 `effect`。审核存档时写入审核人和意见。重新灌数时清空。
- `GET /api/tasks/{task_id}/trend` 返回逐日走势。观察期内实时计算，退款率的对照暂不要求后窗口有数据；出结果后返回保存的走势。
- `POST /api/tasks/{task_id}/reanalyze` 接收 `{version}`，适用于已出结果和已存档的无效任务。`PatrolAnalyst.again()` 以当前身份、`patrol-` 提示词版本记一条执行日志，去掉原主因的取证工具。分析在锁外进行，成功后版本加一，结果存入 `app.tasks.detail.reanalysis`。失败或复核未通过返回 503，不计次数。
- `GET /api/task-candidates?parent_id=` 和 `POST /api/tasks` 的 `parentId` 用于后续任务。后续任务 `attempt = 1`，沿用来源任务的 `anomaly_id`，每个来源任务至多一个。

## 效果验证评测

`PYTHONPATH=backend uv run python -m evals.effects --official` 用预留种子 9101–9120 运行。`evals/effects.py` 在临时库里直接调用 `TaskService` 和 `ClockService`，用 `eval_rw` 读取真值。结果在 `backend/evals/results/effects*`，规则见 `docs/specs/step4-eval.md`。

## 异常与任务页

- 前端 `/tasks/:taskId?` 和 `/clock` 在 `features/workbench`（`Tasks.tsx`、`ClockPage.tsx`、`EffectResult.tsx`、`TaskParts.tsx`），接口封装在 `src/api/tasks.ts`。创建入口 `Suggest` 嵌在异常详情、工作台归因卡片和重新分析结果里。
- 任务和候选带 `goal`、`sample` 两个由固定门槛生成的说明。`GET /api/tasks` 带 `advanced`（时钟是否推进过）和 `events`（最近窗口里的事件编号 → 按去重规则对应的任务编号）。
- 前端把幂等键和进行中的写操作保存在组件之外，同一请求重试沿用原键，收到 409 后重新读取。任务页和时钟页每 15 秒刷新，确认执行和推进时钟前再核对业务日期。推进记录里的验证结果按任务的 `due` 归入对应的推进区间。
- `modules/report/effect_eval.py` 解析 `effects.json`，只收正式结果。汇总在 `GET /api/evaluations` 的 `effects`，明细在 `GET /api/evaluations/{run_id}/effects`，权限同其他评测明细。
- `scripts/e2e_server.py` 可用 `E2E_OVERRIDES` 指定干预效果。行动闭环概览见 `docs/action-overview.md`。

## 质量闭环

规则见 `docs/improve-spec.md`。

- `modules/feedback/cases.py` 收集和标注失败案例，存在 `app.failure_cases` 和 `app.failure_occurrences`。`TurnRunner` 在结束问答执行记录后调用，`FeedbackService` 在保存点踩后调用，出错只记日志。
- 接口在 `api/improve.py`，前缀 `/api/improve`，仅管理员可用：`GET /cases`、`GET /cases/{id}`、`POST /cases/{id}/label`、`POST /cases/{id}/unlabel`。

- `modules/semantic/additions.py` 把 `definitions/additions.yaml` 里的增量配置叠加到基础定义上。`LiveConfig` 保存当前生效的配置，`AskAgent.current()` 为每份配置建一个实例，指标字典也读它。命中增量配置时提示词多一段“已确认的配置”。
- `modules/feedback/drafts.py` 管理 `app.change_drafts`。标注后立即起草，`AskAgent.trial()` 以提问人身份在内存里试跑。
- 草稿接口：`POST /cases/{id}/drafts`、`GET /drafts`、`GET /drafts/{id}`、`PUT /drafts/{id}/question`、`POST /drafts/{id}/retrial`、`POST /drafts/{id}/approve`、`POST /drafts/{id}/reject`。

- `modules/feedback/releases.py` 在批准后于后台开 PR、跑回归并合并，记录在 `app.releases`。通道实现在 `infra/release_git.py` 和 `infra/release_github.py`，回归由 `evals/gate.py` 在临时库上执行，新增回归题在 `modules/semantic/definitions/fixed.yaml`。执行详情的 `configVersion` 是所用的发布版本。详见 `docs/improve-release.md`。
- 发布接口：`GET /releases`、`GET /releases/{id}`、`POST /releases/{id}/revert`。
- 前端改进中心读取上述接口。批准后进入发布详情并轮询回归结果。
- `PYTHONPATH=backend uv run python -m evals.improve --official` 用真实模型跑质量闭环评测。发布通道用本地 git 模拟，回归库独立。结果在 `backend/evals/results/improve*`，规则见 `docs/specs/step5-eval.md`。质量闭环讲解见 `docs/improve-overview.md`。

## 部署与演示保护

- 生产编排在 `deploy/docker-compose.prod.yml`，入口是 Caddy。线上跑在阿里云上海轻量，地址 http://139.196.141.41/ 。当前没有域名，Caddy 只提供 HTTP。说明见 `docs/deploy.md`。面试讲法见 `docs/interview.md`。
- `GET /api/demo/cases` 和 `GET /api/demo/cases/{id}` 公开预置案例。案例数字来自默认模拟数据的语义层查询，存在 `modules/runtime/demo_cases.json`。
- `DEMO_PROTECT=true` 时按 IP 限制接口频率，按 IP 和会话限制提问频率和并发。当日 `app.runs.cost` 合计达到 `DEMO_DAILY_COST_LIMIT` 后，`/api/ask` 和 `/api/agui` 返回 429。
- 北京时间每天 3 点调用模拟器恢复默认数据，并清掉访客会话。`TRUSTED_PROXY=true` 时才读取 `X-Forwarded-For`。

## 防造假门禁

`scripts/guard.py` 在 PR 上检查：已有测试被修改或删除，门禁配置或 CI 被改动。命中时 `Guard / guard` 失败。仓库所有者核对后给 PR 加标签 `gate-change-approved` 放行。放行只对当前提交有效，再推送后要去掉标签重新添加。新增测试和首次创建门禁文件不拦截。需要在分支保护里把 `guard` 设为必需检查才能阻止合并。

`guard.yml` 由 `pull_request_target` 触发，工作流和脚本都取自默认分支，只检出基线代码，PR 内容仅作为 git 对象读取。GitHub 默认在公开仓库拦截该事件，需由作者在 Settings → Actions → Policies 新建策略，只针对 `.github/workflows/guard.yml` 允许 `pull_request_target`。

任意目录下新增或改动可能影响测试和检查的配置文件（如 `conftest.py`、`pytest.toml`、`ruff.toml`、ESLint 和 Playwright 配置）也会被拦截。

guard 只覆盖常见改动，是给作者的提醒，无法穷举绕过方式。例如以作者账号运行的 Agent 可以自己加标签，也可以通过改依赖或业务代码影响检查。最终由作者审阅把关。
