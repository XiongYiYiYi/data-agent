// 执行记录的展示文案和格式化。这个文件不导入其他模块，端到端测试可以直接引用。

type Dict = Record<string, unknown>;

export const STATUS: Record<string, { label: string; style: string }> = {
  succeeded: { label: "成功", style: "bg-blue-50 text-blue-700" },
  running: { label: "运行中", style: "bg-sky-50 text-sky-700" },
  interrupted: { label: "等待澄清", style: "bg-indigo-50 text-indigo-700" },
  rejected: { label: "拒答", style: "bg-zinc-100 text-zinc-600" },
  forbidden: { label: "无权限", style: "bg-violet-50 text-violet-700" },
  invalid: { label: "校验失败", style: "bg-amber-50 text-amber-800" },
  failed: { label: "出错", style: "bg-rose-50 text-rose-700" },
  cancelled: { label: "已取消", style: "bg-zinc-100 text-zinc-600" },
};

export const EVENT_STATUS: Record<string, { label: string; style: string }> = {
  ok: { label: "正常", style: "text-zinc-500" },
  invalid: { label: "未通过", style: "text-amber-700" },
  forbidden: { label: "无权限", style: "text-violet-700" },
  error: { label: "出错", style: "text-rose-700" },
};

export const KIND: Record<string, string> = { step: "步骤", model: "模型", tool: "工具", query: "查询" };

const EVENTS: Record<string, string> = {
  recall: "识别指标",
  parse: "理解问题",
  apply: "应用选择",
  execute: "执行查询",
  repair: "修正查询",
  conclude: "生成并校验结论",
  retrieve: "召回指标和模板",
  parse_intent: "解析问题",
  repair_query: "改写查询",
  pick_facts: "挑选结论要点",
  query: "语义查询",
  scope_check: "权限检查",
  validate_intent: "校验解析结果",
  render_template: "套用查询模板",
  check_numbers: "校验结论数字",
  clarified: "确认所选指标",
  cancel: "取消提问",
  backfill: "补写上次结果",
  stop: "用户停止",
  abort: "中止执行",
  attribute: "确定基期并拆解",
  investigate: "取证、推断并复核",
  decompose: "拆解指标变化",
  attribution: "归因取数",
  evidence_metrics: "读取证据对象指标",
  evidence_query: "取证查询",
  hypothesize: "提出假设",
  hypotheses: "假设清单",
  tool_inventory: "核查库存",
  tool_budget: "核查预算",
  tool_feedback: "核查质量反馈",
  tool_campaigns: "核查活动",
  next_tool: "选择下一步取证",
  infer_cause: "推断主因",
  check_evidence: "检查证据条件",
  review_cause: "复核推理",
  review: "复核结果",
  retry_infer: "重新推断",
  attribution_result: "归因结果",
};

const EVIDENCE: Record<string, string> = { inventory: "断货记录", budget: "广告预算", feedback: "质量反馈数", feedback_text: "质量反馈内容", campaigns: "活动" };

const INTENTS: Record<string, string> = {
  query: "查询",
  attribution: "归因",
  template: "模板查询",
  clarify: "澄清",
  unsupported: "不支持",
  forbidden: "越权",
};

const REASONS: Record<string, string> = {
  max_steps: "步骤过多，已停止",
  timeout: "执行超时",
  max_cost: "费用达到上限，已停止",
  model_error: "模型服务不可用",
  no_result: "没能按所选指标完成查询",
  stopped: "用户停止了这次分析",
  out_of_scope: "超出数据权限",
  coverage: "超出数据权限",
  unknown_template: "未知的查询模板",
  invalid_param: "模板参数不合法",
};

const SOURCES: Record<string, string> = { default: "默认挑选", model: "模型挑选", fallback: "模型挑选无效，改用默认" };
const GRAINS: Record<string, string> = { day: "按日", week: "按周", month: "按月" };
const REGIONS: Record<string, string> = { east: "华东", south: "华南", north: "华北", southwest: "西南" };

const pick = (table: Record<string, string>, key: unknown) => {
  const k = String(key);
  return Object.hasOwn(table, k) ? table[k] : k;
};

export const eventLabel = (name: string) => pick(EVENTS, name);
export const intentLabel = (intent: string | null) => (intent ? pick(INTENTS, intent) : "—");
export const reasonText = (reason: string) => pick(REASONS, reason);
export const scopeLabel = (scope: string) => (scope === "all" ? "全部区域" : `仅${pick(REGIONS, scope)}`);

export function durationText(ms: number | null): string {
  if (ms === null) return "—";
  if (ms < 1000) return `${ms} 毫秒`;
  return `${(ms / 1000).toFixed(1)} 秒`;
}

/** 成本单位为人民币元。过小的金额多保留几位，避免显示成 0。 */
export function costText(cost: unknown): string {
  const n = Number(cost);
  if (!Number.isFinite(n)) return "—";
  return `¥${n.toFixed(n > 0 && n < 0.0001 ? 6 : 4)}`;
}

const TIME = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});

/** 按北京时间显示。 */
export const timeText = (iso: string) => TIME.format(new Date(iso));

export const shortVersion = (v: string) => (/^[0-9a-f]{8,}$/.test(v) ? v.slice(0, 7) : v);

const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : v === undefined || v === null ? [] : [v]);
const dict = (v: unknown): Dict => (v && typeof v === "object" && !Array.isArray(v) ? (v as Dict) : {});

export type Names = (key: string) => string;

function period(v: unknown): string {
  const { start, end } = dict(v);
  if (!start || !end) return "—";
  return start === end ? String(start) : `${start} 至 ${end}`;
}

/** unit 是指标单位。比率指标的变化是差值，其余是相对变化。 */
export function columnLabel(key: string, name: Names, unit?: string): string {
  const [base, suffix] = key.split("__");
  if (suffix === "previous") return `${name(base)}（上期）`;
  if (suffix === "change") return `${name(base)}（${!unit ? "变化" : unit === "ratio" ? "差值" : "相对变化"}）`;
  return name(key);
}

/** 一步执行里值得直接展示的信息。 */
export function eventNote(detail: Dict, name: Names): string {
  const notes: string[] = [];
  const names = (v: unknown) => list(v).map((k) => name(String(k))).join("、");
  if ("metrics" in detail) notes.push(list(detail.metrics).length ? `指标：${names(detail.metrics)}` : "没有召回指标");
  if (list(detail.templates).length) notes.push(`模板：${list(detail.templates).join("、")}`);
  if (detail.metric) notes.push(name(String(detail.metric)));
  if ("input_tokens" in detail) {
    const cached = Number(detail.cached_tokens) ? `（缓存 ${detail.cached_tokens}）` : "";
    notes.push(`输入 ${detail.input_tokens}${cached} / 输出 ${detail.output_tokens} token`, costText(detail.cost));
    if (Number(detail.attempts) > 1) notes.push(`尝试 ${detail.attempts} 次`);
  }
  if (typeof detail.rows === "number") notes.push(`返回 ${detail.rows} 行`);
  if (detail.source) notes.push(`${pick(SOURCES, detail.source)}，${list(detail.facts).length} 条要点`);
  if (detail.message) notes.push(String(detail.message));
  else if (detail.code) notes.push(reasonText(String(detail.code)));
  if (detail.error) notes.push(detail.error === "CancelledError" ? "已中止" : String(detail.error));
  return notes.join(" · ");
}

export function queryFacts(spec: Dict, result: Dict, name: Names, value: (dim: string, v: string) => string = (_, v) => v): [string, string][] {
  const names = (v: unknown) => list(v).map((k) => name(String(k))).join("、");
  const dims = list(spec.dimensions);
  const facts: [string, string][] = [
    ["指标", names(spec.metrics)],
    ["拆分维度", dims.length ? names(dims) + (dims.includes("time") ? `（${pick(GRAINS, spec.time_grain ?? "day")}）` : "") : "不拆分"],
    ["时间范围", period(spec.time_range)],
  ];
  if (typeof spec.evidence === "string") facts.splice(0, 2, ["取证数据", pick(EVIDENCE, spec.evidence)]);
  if (result.previous) facts.push(["对比期", period(result.previous)]);
  for (const f of list(spec.filters).map(dict)) facts.push([name(String(f.dimension)), list(f.value).map((v) => value(String(f.dimension), String(v))).join("、")]);
  const order = list(spec.order_by).map(dict);
  if (order.length) facts.push(["排序", order.map((o) => `${columnLabel(String(o.field), name)}${o.direction === "asc" ? "升序" : "降序"}`).join("、")]);
  return facts;
}

export function queryTable(result: Dict) {
  return {
    columns: list(result.columns).map(String),
    rows: list(result.rows).map(dict),
    truncated: result.truncated === true,
  };
}

/** 失败的查询要保留空值，空值本身可能就是出错原因。 */
export const jsonText = (value: Dict, keepNull = false) =>
  `{\n${Object.entries(value).filter(([, v]) => keepNull || v !== null).map(([k, v]) => `  ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(",\n")}\n}`;
