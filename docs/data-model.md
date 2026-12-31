# 问数切片表清单

依据 `docs/plan.md`、`docs/architecture.md`、`docs/progress.md`、`backend/migrations/versions/0001_skeleton.py` 和已确认的指标、维度、权限口径。沿用现有四个 schema：`biz`、`app`、`eval`、`checkpoint`。

## 1. 通用约定

| 项目 | 约定 |
| --- | --- |
| 阶段标记 | **已存在**；**已存在·扩展**（问数切片加字段）；**问数**（本切片新建）；**后续·切片名** |
| 时间 | 时刻用 `timestamptz`，同时落一个北京时间自然日 `date` 列，查询只按日列过滤。区间首尾都包含 |
| 对比期 | 紧邻本期之前的等长区间。例如本期 11-08 至 11-14，对比期为 11-01 至 11-07 |
| 金额 | `numeric(14,2)`，单位元，计算时按分取整 |
| 区域 | 固定四行：`east` 华东、`south` 华南、`north` 华北、`southwest` 西南 |
| 渠道 | 固定取值 `app`、`mini_program`、`web`，用 `CHECK` 约束，中文名放在语义层 YAML，不单独建表 |
| 品类、时间 | 品类作为 `biz.products` 的一列；日、周、月由日列截断得到，不建日历表 |
| 区域列 | 所有事实表都带非空 `region_id`，建 `(region_id, 日列)` 索引。子表用含 `region_id` 的复合外键，保证与父表区域一致 |
| 可见范围 | 应用表的 `scope` 取 `all` 或某个 `region_id`，表示该记录产生时的数据范围 |
| 不建表的内容 | 指标定义、同义词、查询模板、回归集放仓库 YAML；留出集放私有仓库；会话锁沿用咨询锁 |

## 2. 业务数据（`biz`）

| 表 | 阶段 | 粒度 | 区域列 | 关键字段 | 服务功能 |
| --- | --- | --- | --- | --- | --- |
| `schema_marker` | 已存在 | 占位一行 | 无 | `id`、`note` | 骨架占位。保留，不授权给只读角色 |
| `regions` | 问数 | 一个区域 | `region_id`（主键） | `region_id`、`name` | 区域维度、权限范围 |
| `products` | 问数 | 一个商品 | 无（全国共用目录） | `product_id`、`name`、`category`、`list_price`、`unit_cost`（敏感） | 商品、品类维度 |
| `orders` | 问数 | 一张订单 | `region_id` | `order_id`、`channel`、`status`、`paid_at`、`paid_date`、`paid_amount` | 订单实付总额，作为分摊对账基准 |
| `order_items` | 问数 | 一张订单中的一个商品 | `region_id` | `order_item_id`、`order_id`、`product_id`、`channel`、`paid_date`、`quantity`、`gross_amount`、`paid_amount`（分摊后）；唯一 `(order_id, product_id)` | GMV、支付订单数、销量、客单价 |
| `refunds` | 问数 | 一条订单明细的一笔退款 | `region_id` | `refund_id`、`order_item_id`、`product_id`、`channel`、`status`、`completed_at`、`completed_date`、`refund_amount` | 退款金额、退款率 |
| `traffic_daily` | 问数 | 日 × 区域 × 渠道 | `region_id` | `stat_date`、`channel`、`visitors`；主键 `(stat_date, region_id, channel)` | 访客数、转化率 |
| `ad_spend_daily` | 问数 | 日 × 区域 × 渠道 | `region_id` | `stat_date`、`channel`、`spend_amount`；主键同上 | 广告花费、广告投产比 |
| `ad_budgets` | 问数 | 区域 × 渠道 × 生效起始日 | `region_id` | `channel`、`effective_from`、`daily_budget`，生效到下一条之前 | 归因取证、调整投放预算 |
| `inventory_daily` | 问数 | 日 × 区域 × 商品 | `region_id` | `stat_date`、`product_id`、`on_hand_qty`、`inbound_qty` | 归因取证、补货 |
| `campaigns` | 问数 | 一次活动在一个区域内的一个作用对象 | `region_id` | `campaign_id`、`campaign_group`、`name`、`kind`、`start_date`、`end_date`、`channel`、`category`、`product_id` | 归因取证 |
| `quality_feedback` | 问数 | 一条商品质量反馈 | `region_id` | `feedback_id`、`product_id`、`order_item_id`（可空）、`feedback_date`、`issue_type`、`rating`、`content` | 归因取证、排查商品质量 |

补充说明：

- 未支付订单的 `paid_date` 为空，未完成退款的 `completed_date` 为空，用 `CHECK` 保证状态与日期一致。
- `order_items` 和 `refunds` 冗余 `channel`、日期和 `product_id`，单表即可完成聚合。订单支付后这些值不再变化。
- 一笔退款涉及多个商品时拆成多行。同一明细的已完成退款累计不超过该明细分摊后的 `paid_amount`。
- `campaigns` 的 `channel`、`category`、`product_id` 为空表示该维度不限。全国活动按区域拆成四行，用 `campaign_group` 关联，避免出现区域为空的行。
- 库存、活动、质量反馈和广告预算本切片建表并灌入模拟数据，不开放为问数指标。

## 3. 应用数据（`app`）

应用表没有统一的区域列，下表“区域列”一栏写实际承担范围控制的字段。

| 表 | 阶段 | 粒度 | 区域列 | 关键字段 | 服务功能 |
| --- | --- | --- | --- | --- | --- |
| `users` | 已存在·扩展 | 一个账号 | 新增 `region_id`（可空） | 已有 `id`、`display_name`、`role`；新增 `region_id`、`password_hash`、`is_demo` | 登录、角色、演示账号切换 |
| `auth_sessions` | 问数 | 一次登录 | 无，经 `user_id` 取得 | `token_hash`、`user_id`、`expires_at`、`revoked_at` | 正式登录态 |
| `threads` | 已存在·扩展 | 一个会话 | 新增 `scope` | 已有 `id`、`owner_id`、`created_at`；新增 `title`、`scope`、`last_query`、`updated_at`，补 `owner_id` 外键 | 会话列表、多轮追问 |
| `messages` | 已存在 | 一条消息 | 无，继承会话 | `thread_id`、`message_id`、`role`、`content` | 对话历史 |
| `content_blocks` | 已存在 | 一个内容块 | 无，继承会话 | `seq`、`block_id`、`thread_id`、`turn_id`、`kind`、`body`、`extra` | 回答卡片、历史还原 |
| `interrupts` | 已存在 | 一个会话当前的中断 | 无，继承会话 | `thread_id`、`turn_id`、`payload`（问答流程另存 `internal`） | 澄清恢复，中断状态以本表为准 |
| `runs` | 问数 | 一次执行（对应一个 `runId`） | `scope` | `run_id`、`thread_id`、`turn_id`、`user_id`、`intent`、`status`、`reject_reason`、`duration_ms`、`tokens`、`cost`、`code_version`、`prompt_version`、`model` | 执行记录、拒答记录、成本统计 |
| `run_events` | 问数 | 一次执行中的一个步骤或工具调用 | `scope` | `run_id`、`step_no`、`kind`、`name`、`status`、`duration_ms`、`detail` | 执行步骤、依据面板 |
| `query_results` | 问数 | 一次查询 | `scope` | `query_id`、`run_id`、`query_spec`、`sql_text`、`result`、`data_as_of`、`semantic_version` | 数字校验、依据面板、对账后补写内容块 |
| `clock` | 问数 | 全表一行 | 无 | `id = 1`、`current_date_cn`、`version`、`last_advance_key`、`updated_at` | 相对日期换算；推进在行动闭环实现 |
| `clock_advances` | 已存在·行动闭环 | 一次时钟推进 | 无 | `advance_id`、`idempotency_key`、`days`、`from_date`、`to_date`、`from_version`、`used_days`、`status`、`result` | 时钟推进的幂等、累计上限和恢复 |
| `anomalies` | 已存在·归因 | 一个对象、指标、日期上的一次异常 | `region_id` | `anomaly_id`、`object_type`、`object_id`、`metric`、`anomaly_date`、`baseline`、`impact_amount`、`cause`、`evidence` | 巡检、异常列表、剔除已知异常日 |
| `tasks` | 已存在·归因 | 一个待处理任务 | `region_id`（兼作范围） | `task_id`、`anomaly_id`、`object_id`、`metric`、`action`、`time_window`、`status`、`version`、`idempotency_key`、`attempt`（0 或 1）；唯一 `(region_id, object_id, metric, action, time_window, attempt)` | 任务、确认与驳回 |
| `jobs` | 已存在·归因 | 一个后台任务 | `scope` | `job_id`、`kind`、`initiator_id`、`payload`、`status`、`attempts`、`run_after`、`locked_until`、`dedupe_key` | 巡检、推进时间、效果验证 |
| `intervention_events` | 已存在·行动闭环 | 一次已确认的干预 | `region_id` | `event_id`、`task_id`（唯一）、`object_type`、`object_id`、`action`、`params`、`effective_date` | 后端与模拟器的唯一约定 |
| `effect_checks` | 已存在·行动闭环 | 一个任务的效果验证 | `region_id` | `task_id`、`control_object_ids`、`window_days`、`diff_in_diff`、`verdict`、`reason`、`detail`、`reviewed_by`、`review_note` | 效果验证、审核存档 |
| `feedback` | 问数 | 一次赞踩 | `scope` | `run_id`、`user_id`、`rating`、`comment` | 回答反馈 |
| `failure_cases` | 质量闭环 | 一个失败案例 | `scope` | `case_id`、`run_id`、`source`、`confirmed_cause`、`status`；扩展阶段加 `suggested_cause` | 失败收集、人工标注 |
| `change_drafts` | 后续·质量闭环 | 一份变更草稿 | 无（仅管理员） | `draft_id`、`case_id`、`kind`、`patch`、`status`、`pr_url`、`commit_sha`、`fail_count` | 变更审批、发布历史 |
| `weekly_reports` | 后续·扩展 | 一周 × 一个范围 | `scope` | `week_start`、`content`、`generated_at` | 经营周报 |
| `retrieval_docs` | 后续·扩展 | 一条可召回问法 | 无 | `target`、`text`、`embedding` | 混合检索 |
| `user_memories` | 后续·扩展 | 一个用户的一项偏好 | 无，按 `user_id` | `user_id`、`key`、`value` | 用户记忆 |

- `users` 约束：`role = 'region'` 时 `region_id` 必填，其余角色为空；`admin` 必须有 `password_hash` 且 `is_demo = false`。现有 `hq`、`east` 两行保留并补齐字段。
- 归因阶段为这三张表补充了租约、结果、事件分组等字段，见 `docs/architecture.md` 的“后台任务与巡检”。
- 行动闭环为 `tasks` 增加 `archived` 状态和来源、起点、确认日、参数、时间线字段，`anomaly_id` 可空；另建 `task_requests` 和 `data_loads`。重新分析的结果存在 `tasks.detail`，后续任务用 `parent_id` 关联来源任务。见 `docs/architecture.md` 的“行动任务接口”。异常与任务页直接读取这些表对应的接口，没有新增表。
- 质量闭环为 `failure_cases` 增加提问、次数、说明、失败次数和处理记录，另建 `failure_occurrences` 记录每次出现。见 `docs/improve-spec.md`。
- 澄清恢复会产生新的 `runId`，同一次问答用 `(thread_id, turn_id)` 串起来。
- `query_results` 先于内容块落库，内容块在 `extra` 里记录 `query_id`，用于处理 `docs/progress.md` 提到的结论丢失和补写。

## 4. 评测与检查点

| 表 | 阶段 | 粒度 | 区域列 | 关键字段 | 服务功能 |
| --- | --- | --- | --- | --- | --- |
| `eval.schema_marker` | 已存在 | 占位一行 | 无 | `id`、`note` | 骨架占位，保留 |
| `eval.ground_truth` | 问数 | 一个预埋异常 | `region_id` | `anomaly_id`、`seed`、`anomaly_type`、`object_type`、`object_id`、`start_date`、`end_date`、`params` | 模拟器真值，与 Agent 隔离 |
| `eval.sim_runs` | 已存在·行动闭环 | 全表一行 | 无 | `seed`、`origin_date`、`days`、`scale`、`scenario`、`overrides`、`applied_overrides` | 追加数据所需的生成参数 |
| `eval.intervention_truth` | 已存在·行动闭环 | 一次干预的真实效果 | 无 | `event_id`、`anomaly_id`、`outcome`、`delay_days`、`recovered_on`、`params` | 效果验证评测，与 Agent 隔离 |
| `eval.eval_runs` | 后续·归因 | 一次评测运行 | 无 | `eval_run_id`、`variant`、`code_version`、`sample_size`、`summary`、`cost` | 评测报告页；问数切片的结果先存文件 |
| `eval.eval_case_results` | 后续·归因 | 一次运行中的一道题 | 无 | `eval_run_id`、`case_id`、`passed`、`latency_ms`、`detail` | 逐题胜负 |
| `checkpoint.*` | 已存在 | 由 LangGraph 决定 | 无，经 `thread_id` 校验归属 | LangGraph 自建，Alembic 忽略 | 澄清后恢复 |

## 5. 指标映射

“全部”指时间、区域、渠道、品类、商品；“三项”指时间、区域、渠道。品类经 `product_id` 关联 `biz.products.category`。

| 指标 | 表与字段 | 计算 | 日期列 | 可拆维度 |
| --- | --- | --- | --- | --- |
| GMV `gmv` | `order_items.paid_amount` | `SUM` | `paid_date` | 全部 |
| 支付订单数 `paid_orders` | `order_items.order_id` | `COUNT(DISTINCT order_id)` | `paid_date` | 全部 |
| 销量 `units_sold` | `order_items.quantity` | `SUM` | `paid_date` | 全部 |
| 客单价 `aov` | 派生 | `gmv ÷ paid_orders` | `paid_date` | 全部 |
| 访客数 `visitors` | `traffic_daily.visitors` | `SUM` | `stat_date` | 三项 |
| 转化率 `conversion_rate` | 派生 | `paid_orders ÷ visitors` | 各自日期列 | 三项 |
| 退款金额 `refund_amount` | `refunds.refund_amount`，`status = 'completed'` | `SUM` | `completed_date` | 全部 |
| 退款率 `refund_rate` | 派生 | `refund_amount ÷ gmv` | 各自日期列 | 全部 |
| 广告花费 `ad_spend` | `ad_spend_daily.spend_amount` | `SUM` | `stat_date` | 三项 |
| 广告投产比 `ad_roi` | 派生 | `gmv ÷ ad_spend` | 各自日期列 | 三项 |

- 订单类指标只统计 `paid_date IS NOT NULL` 的行。
- 比率先分别汇总分子、分母再相除；跨事实表时各自聚合后按维度全外连接。分母为 0 时结果为空。
- 支付订单数在商品、品类维度上不可加，合计行要重新去重。
- 对“三项”指标按商品或品类分组或筛选，语义层一律拒绝。
- 退款率的分子可能来自更早支付的订单，可以超过 100%。

## 6. 权限落地

### 6.1 数据库角色

| 数据库角色 | 使用者 | 权限 |
| --- | --- | --- |
| `ro_hq` | 总部、管理员的分析查询 | `biz` 全部区域只读，含 `unit_cost` |
| `ro_east`、`ro_south`、`ro_north`、`ro_southwest` | 对应区域负责人 | `biz` 本区域只读，不含 `unit_cost` |
| `biz_writer` | 模拟器、业务写入 | 读写 `biz`，只读 `app.clock` 和 `app.intervention_events` |
| `app_rw` | 后端应用 | 读写 `app`，拥有 `checkpoint` schema 以便 LangGraph 启动时建表，不访问 `biz` |
| `eval_rw` | 评测程序、模拟器写真值 | 读写 `eval` |
| 迁移账号 | Alembic | 拥有表结构，不用于运行时 |

当前 `docker-compose.yml` 使用超级用户 `data_agent`，它会绕过行级安全。问数切片需把运行时连接换成上表角色，这些角色都是 `NOSUPERUSER NOBYPASSRLS`，且互不隶属。

### 6.2 落地方式

| 要求 | 落地方式 |
| --- | --- |
| 行级默认拒绝 | 每张 `biz` 表 `ENABLE` 并 `FORCE ROW LEVEL SECURITY`。每个区域角色一条 `FOR SELECT TO ro_east USING (region_id = 'east')`，`ro_hq` 为 `USING (true)`，`biz_writer` 单独放行。区域等初始数据由迁移写入时，临时放开表所有者或由 `biz_writer` 灌入。没有策略的角色读不到任何行。`regions` 同样按区域过滤，`products` 对五个只读角色放行全部行 |
| 只读 | 只授予 `SELECT`，并设 `default_transaction_read_only` 和 `statement_timeout`。收回 `PUBLIC` 的默认权限，只读角色无权访问 `app`、`eval`、`checkpoint` |
| 越权拒答 | 语义层在执行前检查：区域负责人请求其他区域、跨区域对比、总部汇总或占全国比例时直接拒答。未指定区域时自动限定为本区域，并在口径说明中展示 |
| 会话与执行记录 | 由 `runtime` 校验 `owner_id` / `user_id`。管理员的读取路径单独放开，提问、恢复等写路径仍只认本人。读取历史时同时核对 `scope` 未超出当前权限 |
| 指标字典 | 所有已登录角色可读，直接读语义层 YAML |
| 验证 | 用各角色直连数据库测试越权读取，并保留关闭行级安全后必须失败的反向对照 |

### 6.3 商品成本隔离

- 区域角色只获得 `biz.products` 除 `unit_cost` 以外各列的 `GRANT SELECT (列...)`，且没有整表 `SELECT`。`ro_hq` 获得整表 `SELECT`。
- 公共视图 `biz.v_products WITH (security_invoker = true)` 只列非敏感字段，供所有角色使用。若视图里带上 `unit_cost`，区域角色查询该视图会整体报权限错误。
- 成本视图 `biz.v_product_costs WITH (security_invoker = true)` 只授权给 `ro_hq`。
- 其他业务表不存成本、毛利等可反推成本的字段。10 个指标都不使用成本，本切片用授权测试证明隔离生效。

### 6.4 跨区域去重访客

模拟器为每个访客每天指定唯一的区域和渠道，同一访客当天只落入 `traffic_daily` 的一行。

- 表内只存去重后的计数，不存访客明细。
- 任意组合都用 `SUM(visitors)`：总部当日访客数等于四个区域之和，跨天直接累加。
- 不另存全国去重总数，区域角色无法读到总部口径，归因的 LMDI 拆解也能保持可加。

### 6.5 订单金额分摊

写入时一次性分摊并落库，查询时不再计算。

1. 以分为单位，按各明细 `gross_amount`（单价 × 数量）占订单合计的比例分摊 `orders.paid_amount`。
2. 每行先向下取整，剩余的分按小数余数从大到小逐行加 1 分，余数相同按 `product_id` 升序。
3. 例：实付 100.00 元，三条明细原价相同，分得 33.34、33.33、33.33。
4. 约束每张已支付订单至少有一条明细且 `gross_amount` 合计大于 0。灌数后校验每单明细 `paid_amount` 之和等于订单 `paid_amount`。
5. GMV 无论是否拆分都取 `order_items.paid_amount`，因此各商品、各品类之和等于总额。

## 7. 已确认的取舍

| 问题 | 决定 | 未采用的方案 |
| --- | --- | --- |
| 同一访客当天跨区域或跨渠道怎么算 | 每天只归属一个区域和一个渠道，各处直接累加 | 保留访客明细并实时去重：各区域之和会大于总部总数，存储和查询成本更高，归因拆解也要额外处理 |
| 多个访客使用同一演示账号时是否共用会话 | 问数切片里总部和每个区域各共用一个演示账号，上线前再按浏览器隔离 | 现在就为每个浏览器生成独立账号：需要增加账号生成和清理逻辑 |
