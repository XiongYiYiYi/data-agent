// 质量闭环原型的规则。正式实现时这些判断都在后端。

export const ROOT = "/prototype/improve";
export const MAX_REGRESSIONS = 2;
export const MAX_FAILURES = 2;
export const SUITE = { total: 96, passed: 92 };

export const SOURCES = ["点踩", "拒答", "校验失败", "执行出错"] as const;
export type Source = (typeof SOURCES)[number];

export type Cause = "缺同义词" | "缺查询模板" | "需要改代码" | "超出支持范围" | "不是问题";
export type Kind = "synonym" | "template";
export const KIND_NAMES: Record<Kind, string> = { synonym: "新增同义词", template: "新增查询模板" };

export const CAUSES: { cause: Cause; kind?: Kind; next: "起草变更" | "记录待开发" | "关闭"; hint: string }[] = [
  { cause: "缺同义词", kind: "synonym", next: "起草变更", hint: "指标或维度存在，但系统不认识这个叫法" },
  { cause: "缺查询模板", kind: "template", next: "起草变更", hint: "现有指标和维度能组合出来，但缺少对应的问法" },
  { cause: "需要改代码", next: "记录待开发", hint: "缺少指标、数据或功能，配置解决不了" },
  { cause: "超出支持范围", next: "关闭", hint: "不属于经营数据分析，拒答是对的" },
  { cause: "不是问题", next: "关闭", hint: "回答正确，或是偶发故障" },
];
export const causeOf = (c: Cause) => CAUSES.find((x) => x.cause === c)!;

export interface Synonym { kind: "synonym"; target: string; alias: string }
export interface Template { kind: "template"; key: string; name: string; keywords: string[]; examples: string[]; metrics: string[]; dimensions: string[]; period: string; compare: boolean; limit?: number }
export type Change = Synonym | Template;

export const TARGETS: Record<string, { name: string; type: "metric" | "dimension"; aliases: string[]; product?: boolean; noProduct?: boolean }> = {
  gmv: { name: "GMV", type: "metric", aliases: ["成交额", "销售额", "交易额", "成交金额"] },
  paid_orders: { name: "支付订单数", type: "metric", aliases: ["订单数", "订单量", "单量"] },
  units_sold: { name: "销量", type: "metric", aliases: ["销售件数", "件数", "销售量"] },
  aov: { name: "客单价", type: "metric", aliases: ["笔单价", "平均订单金额"] },
  visitors: { name: "访客数", type: "metric", aliases: ["UV", "流量", "访客"], noProduct: true },
  conversion_rate: { name: "转化率", type: "metric", aliases: ["支付转化率", "下单转化率"], noProduct: true },
  refund_amount: { name: "退款金额", type: "metric", aliases: ["退款额", "退款"] },
  refund_rate: { name: "退款率", type: "metric", aliases: [] },
  ad_spend: { name: "广告花费", type: "metric", aliases: ["投放花费", "广告费", "投放费用"], noProduct: true },
  ad_roi: { name: "广告投产比", type: "metric", aliases: ["投产比", "ROI", "ROAS"], noProduct: true },
  time: { name: "时间", type: "dimension", aliases: ["日期", "每天", "按天", "趋势"] },
  region: { name: "区域", type: "dimension", aliases: ["地区", "大区"] },
  channel: { name: "渠道", type: "dimension", aliases: ["平台", "端"] },
  category: { name: "品类", type: "dimension", aliases: ["类目", "分类"], product: true },
  product: { name: "商品", type: "dimension", aliases: ["单品", "SKU", "产品"], product: true },
};
export const TEMPLATES: Record<string, { name: string; keywords: string[] }> = {
  metric_trend: { name: "指标趋势", keywords: ["趋势", "走势", "变化趋势", "每天", "逐日"] },
  metric_by_dimension: { name: "按维度对比", keywords: ["对比", "排名", "分布", "拆分"] },
  overview: { name: "经营概览", keywords: ["经营情况", "经营概览", "整体数据", "大盘", "经营状况"] },
  region_compare: { name: "区域对比", keywords: ["各区域", "哪个区域", "区域对比", "各地区", "区域排名"] },
  top_products: { name: "商品排行", keywords: ["排行", "排行榜", "热销", "卖得最好的商品", "爆款"] },
};
export const PERIODS: Record<string, string> = { yesterday: "昨天", last_7_days: "近 7 天", last_week: "上周", last_30_days: "近 30 天" };

export const nameOf = (k: string) => TARGETS[k]?.name ?? k;
export const titleOf = (c: Change) => (c.kind === "synonym" ? `为“${nameOf(c.target)}”新增同义词“${c.alias}”` : `新增查询模板“${c.name}”`);
export const fileOf = (c: Change) => `backend/app/modules/semantic/definitions/${c.kind === "synonym" ? "model.yaml" : "templates.yaml"}`;

const WORD = /^[\u4e00-\u9fa5A-Za-z0-9 ]{2,12}$/;
const norm = (s: string) => s.trim().toLowerCase();

export interface Check { name: string; ok: boolean; note: string }

/** 代码校验。live 是已发布且未回滚的变更。 */
export function validate(c: Change, live: Change[] = []): Check[] {
  const check = (name: string, problem: string | undefined, fine: string): Check => ({ name, ok: !problem, note: problem ?? fine });
  if (c.kind === "synonym") {
    const t = TARGETS[c.target];
    const taken = [
      ...Object.entries(TARGETS).flatMap(([k, x]) => [x.name, ...x.aliases].map((w) => [w, k])),
      ...live.flatMap((l) => (l.kind === "synonym" ? [[l.alias, l.target]] : [])),
    ].find(([w]) => norm(w) === norm(c.alias));
    return [
      check("目标存在", t ? undefined : `语义层里没有“${c.target}”`, `${t?.type === "dimension" ? "维度" : "指标"} ${c.target}`),
      check("用词合法", WORD.test(c.alias) ? undefined : "只允许 2–12 个汉字、字母或数字", "2–12 个汉字、字母或数字"),
      check("没有冲突", taken && `“${c.alias}”已属于${nameOf(taken[1])}`, "不与已有名称和同义词重复"),
    ];
  }
  const others = { ...TEMPLATES, ...Object.fromEntries(live.flatMap((l) => (l.kind === "template" ? [[l.key, l]] : []))) };
  const bad = [...c.metrics.filter((m) => TARGETS[m]?.type !== "metric"), ...c.dimensions.filter((d) => TARGETS[d]?.type !== "dimension")];
  const clash = c.dimensions.some((d) => TARGETS[d]?.product) ? c.metrics.find((m) => TARGETS[m]?.noProduct) : undefined;
  const shape = !/^[a-z][a-z0-9_]{2,31}$/.test(c.key) ? "模板编号只能用小写字母、数字和下划线"
    : !c.metrics.length || c.metrics.length > 5 ? "指标需要 1–5 个"
    : !PERIODS[c.period] ? `不支持的时间范围 ${c.period}`
    : !c.keywords.length || !c.keywords.every((w) => WORD.test(w)) ? "关键词只允许 2–12 个汉字、字母或数字"
    : c.examples.some((e) => e.length > 40 || /[\n:{}<>]/.test(e)) ? "示例问法含有不允许的字符" : undefined;
  let dup = others[c.key] ? `模板编号 ${c.key} 已存在` : undefined;
  for (const o of Object.values(others)) {
    const w = c.keywords.find((k) => o.keywords.includes(k));
    if (!dup && w) dup = `关键词“${w}”已被“${o.name}”使用`;
  }
  return [
    check("结构合法", shape, "只使用允许的字段和取值"),
    check("指标和维度存在", bad.length ? `语义层里没有 ${bad.join("、")}` : undefined, [...c.metrics, ...c.dimensions].map(nameOf).join("、")),
    check("组合可用", clash && `${nameOf(clash)}不能按商品或品类拆分`, "所选指标支持这些维度"),
    check("没有冲突", dup, "编号和关键词不与已有模板重复"),
  ];
}
export const valid = (checks: Check[]) => checks.every((c) => c.ok);

const list = (xs: string[]) => `[${xs.join(", ")}]`;

/** 由代码把结构化配置写成 YAML。 */
export function toYaml(c: Change): string {
  if (c.kind === "synonym") {
    const t = TARGETS[c.target];
    return [`${t?.type === "dimension" ? "dimensions" : "metrics"}:`, `  ${c.target}:`, `    aliases: ${list([...(t?.aliases ?? []), c.alias])}`].join("\n");
  }
  return [
    "templates:", `  ${c.key}:`, `    name: ${c.name}`, `    examples: ${list(c.examples)}`, `    keywords: ${list(c.keywords)}`,
    "    params:", `      period: {type: period, default: ${c.period}}`,
    "    query:", `      metrics: ${list(c.metrics)}`,
    ...(c.dimensions.length ? [`      dimensions: ${list(c.dimensions)}`] : []),
    '      time_range: {preset: "{period}"}',
    ...(c.compare ? ["      compare: previous_period"] : []),
    ...(c.limit ? [`      order_by: [{field: ${c.metrics[0]}, direction: desc}]`, `      limit: ${c.limit}`] : []),
  ].join("\n");
}

const SPAN: Record<string, string> = { yesterday: "yesterday", last_7_days: "d7", last_week: "last_week", last_30_days: "d30" };

/** 随变更加入回归集的新题，期望值取自试跑的查询。 */
export function caseYaml(c: Change, id: string, question: string, user: string): string[] {
  const exp = c.kind === "synonym"
    ? [`metrics: [${c.target}]`, `period: ${question.includes("上周") ? "last_week" : "d7"}`, ...(question.includes("上周") ? ["compare: true"] : [])]
    : [`metrics: ${list(c.metrics)}`, ...(c.dimensions.length ? [`dims: ${list(c.dimensions)}`] : []), `period: ${SPAN[c.period]}`,
      ...(c.compare ? ["compare: true"] : []), ...(c.limit ? [`rank: {by: ${c.metrics[0]}, top: ${c.limit}}`] : [])];
  return [`- id: fixed-${id.toLowerCase()}`, "  category: fixed", ...(user === "hq" ? [] : [`  user: ${user}`]), `  question: ${JSON.stringify(question)}`, `  expect: {${exp.join(", ")}}`];
}

export interface Regression { fresh: boolean; leaks: number; numbers: number; regressed: [string, string][] }

export function gate(r: Regression, revert = false): Check[] {
  const n = r.regressed.length;
  return [
    ...(revert ? [] : [{ name: "新题通过", ok: r.fresh, note: r.fresh ? "1/1" : "0/1" }]),
    { name: "无越权", ok: r.leaks === 0, note: `${r.leaks} 次` },
    { name: "无数字错误", ok: r.numbers === 0, note: `${r.numbers} 次` },
    { name: `原有通过题最多回退 ${MAX_REGRESSIONS} 道`, ok: n <= MAX_REGRESSIONS, note: `${n} 道` },
  ];
}
export const passes = (r: Regression, revert = false) => valid(gate(r, revert));
