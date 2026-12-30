/** 原型假数据：用固定规则生成可复现的数字，结论里的数字都从同一份结果算出。 */

import {
  CATEGORIES,
  CHANNELS,
  METRICS,
  REGIONS,
  metricOf,
  scopeOf,
  type Account,
  type Dimension,
  type MetricId,
  type Region,
} from "./catalog";
import { formatChange, formatValue } from "./format";

export interface Query {
  metric: MetricId;
  dimension: Dimension;
  region?: Region;
  days: 7 | 30;
}

export interface Point {
  label: string;
  value: number;
  previous: number;
}

export interface Step {
  name: string;
  ms: number;
}

export interface Answer {
  query: Query;
  chart: "line" | "bar";
  points: Point[];
  total: number;
  previous: number;
  conclusion: string;
  range: string;
  compareRange: string;
  scope: string;
  steps: Step[];
  sql: string;
  followUps: string[];
}

export type Outcome =
  | { kind: "answer"; answer: Answer }
  | { kind: "invalid"; answer: Answer; reason: string }
  | { kind: "clarify"; question: string; options: { label: string; hint: string; query: Query }[] }
  | { kind: "rejected"; reason: string; suggestions: string[] }
  | { kind: "denied"; reason: string; suggestions: string[] }
  | { kind: "error"; reason: string; failedStep: string }
  | { kind: "stopped"; doneSteps: string[] };

export const STEP_NAMES = ["理解问题", "校验权限", "执行查询", "校验数字"];

const PRODUCTS = ["空气炸锅", "羊毛大衣", "保湿精华", "降噪耳机", "坚果礼盒"];
const REGION_WEIGHT: Record<Region, number> = { 华东: 1.5, 华南: 1.2, 华北: 1.0, 西南: 0.7 };
// 固定的“今天”是 2026-12-30，数据截至前一天。
const LAST_DAY = Date.UTC(2026, 11, 29);
const DAY = 86400000;

function dayLabel(offset: number): string {
  const date = new Date(LAST_DAY - offset * DAY);
  return `${date.getUTCMonth() + 1}/${date.getUTCDate()}`;
}

function rangeLabel(from: number, to: number): string {
  const fmt = (offset: number) => new Date(LAST_DAY - offset * DAY).toISOString().slice(0, 10);
  return `${fmt(from)} 至 ${fmt(to)}`;
}

interface Facts {
  gmv: number;
  orders: number;
  units: number;
  visitors: number;
  refund: number;
  ad: number;
}

const ZERO: Facts = { gmv: 0, orders: 0, units: 0, visitors: 0, refund: 0, ad: 0 };

function facts(region: Region, offset: number): Facts {
  const seed = REGIONS.indexOf(region) * 1.7;
  const weekday = new Date(LAST_DAY - offset * DAY).getUTCDay();
  const weekend = weekday === 0 || weekday === 6 ? 1.18 : 1;
  const wave = 1 + 0.06 * Math.sin(offset * 0.9 + seed) + 0.04 * Math.cos(offset * 2.3 + seed);
  const trend = 1 - offset * 0.006 * (region === "华北" ? -1 : 1);
  const visitors = Math.round(42000 * REGION_WEIGHT[region] * weekend * wave * trend);
  const orders = Math.round(visitors * (0.034 + 0.003 * Math.sin(offset * 0.7 + seed)) * (1 - offset * 0.002));
  const gmv = Math.round(orders * (236 + 14 * Math.cos(offset * 0.5 + seed)) * (1 - offset * 0.004));
  return {
    gmv,
    orders,
    units: Math.round(orders * 1.6),
    visitors,
    refund: Math.round(gmv * (0.062 + 0.01 * Math.sin(offset + seed))),
    ad: Math.round(gmv * (0.11 + 0.012 * Math.cos(offset * 0.8 + seed))),
  };
}

function add(a: Facts, b: Facts): Facts {
  return {
    gmv: a.gmv + b.gmv,
    orders: a.orders + b.orders,
    units: a.units + b.units,
    visitors: a.visitors + b.visitors,
    refund: a.refund + b.refund,
    ad: a.ad + b.ad,
  };
}

function sum(regions: readonly Region[], from: number, days: number): Facts {
  let total = ZERO;
  for (const region of regions) {
    for (let i = 0; i < days; i++) total = add(total, facts(region, from + i));
  }
  return total;
}

// 归一化后各分组之和等于总值。
function normalize(weights: number[]): number[] {
  const total = weights.reduce((a, b) => a + b, 0);
  return weights.map((w) => w / total);
}

function share(f: Facts, gmv: number, orders: number, traffic: number): Facts {
  return {
    gmv: f.gmv * gmv,
    orders: f.orders * orders,
    units: f.units * orders,
    visitors: f.visitors * traffic,
    refund: f.refund * orders,
    ad: f.ad * traffic,
  };
}

function measure(id: MetricId, f: Facts): number {
  switch (id) {
    case "gmv": return f.gmv;
    case "orders": return f.orders;
    case "units": return f.units;
    case "aov": return f.gmv / f.orders;
    case "visitors": return f.visitors;
    case "cvr": return f.orders / f.visitors;
    case "refund": return f.refund;
    case "refund_rate": return f.refund / f.gmv;
    case "ad_spend": return f.ad;
    case "roas": return f.gmv / f.ad;
  }
}

const SPLITS: Record<"渠道" | "品类" | "商品", { labels: readonly string[]; weights: number[] }> = {
  渠道: { labels: CHANNELS, weights: [0.52, 0.33, 0.15] },
  品类: { labels: CATEGORIES, weights: [0.28, 0.24, 0.18, 0.12, 0.18] },
  商品: { labels: PRODUCTS, weights: [0.06, 0.05, 0.045, 0.04, 0.03] },
};

const COLUMN: Record<Dimension, string> = {
  时间: "stat_date",
  区域: "region_name",
  渠道: "channel_name",
  品类: "category_name",
  商品: "product_name",
};

function sqlFor(query: Query, range: string): string {
  const [start, end] = range.split(" 至 ");
  const column = COLUMN[query.dimension];
  const where = [`stat_date BETWEEN '${start}' AND '${end}'`];
  if (query.region) where.push(`region_name = '${query.region}'`);
  const order = query.dimension === "时间" ? column : `${query.metric} DESC`;
  return `SELECT ${column},\n       SUM(...) AS ${query.metric}\nFROM biz.v_daily_facts\nWHERE ${where.join("\n  AND ")}\nGROUP BY ${column}\nORDER BY ${order};`;
}

export function runQuery(input: Query, account: Account): Answer {
  const query = { ...input, region: account.region ?? input.region };
  const metric = metricOf(query.metric);
  const regions = query.region ? [query.region] : REGIONS;
  const now = sum(regions, 0, query.days);
  const before = sum(regions, query.days, query.days);
  const point = (label: string, a: Facts, b: Facts): Point => ({
    label,
    value: measure(query.metric, a),
    previous: measure(query.metric, b),
  });

  let points: Point[];
  if (query.dimension === "时间") {
    points = Array.from({ length: query.days }, (_, i) => {
      const offset = query.days - 1 - i;
      return point(dayLabel(offset), sum(regions, offset, 1), sum(regions, offset + query.days, 1));
    });
  } else if (query.dimension === "区域") {
    points = regions.map((r) => point(r, sum([r], 0, query.days), sum([r], query.days, query.days)));
  } else {
    const { labels, weights } = SPLITS[query.dimension];
    // 商品只展示前几名，其余商品不列出。
    const scale = query.dimension === "商品" ? 0.25 : 1;
    const split = (f: Facts, base: number[]) => {
      const g = normalize(base);
      const o = normalize(base.map((w, i) => w * (0.85 + i * 0.08)));
      const t = normalize(base.map((w, i) => w * (1.15 - i * 0.08)));
      return labels.map((_, i) => share(f, g[i] * scale, o[i] * scale, t[i] * scale));
    };
    const current = split(now, weights);
    const prior = split(before, weights.map((w, i) => w / [1.08, 0.97, 1.03, 0.94, 1.12][i]));
    points = labels.map((label, i) => point(label, current[i], prior[i]));
  }
  if (query.dimension !== "时间") points.sort((a, b) => b.value - a.value);

  const total = measure(query.metric, now);
  const previous = measure(query.metric, before);
  const fmt = (v: number) => formatValue(v, metric.unit);
  const name = /^[A-Z]/.test(metric.name) ? ` ${metric.name} ` : metric.name;
  const subject = `${query.region ?? "全部区域"}近 ${query.days} 天的${name}`;
  const top = points.reduce((a, b) => (b.value > a.value ? b : a));
  const detail =
    query.dimension === "时间"
      ? `单日最高出现在 ${top.label}，达到 ${fmt(top.value)}。`
      : `其中${top.label}最高，达到 ${fmt(top.value)}。`;
  const range = rangeLabel(query.days - 1, 0);

  const followUps = [
    query.dimension === "渠道" ? "按天看趋势" : "按渠道拆开看",
    query.days === 7 ? "看近 30 天" : "看近 7 天",
    query.metric === "gmv" ? "换成客单价" : "换成 GMV",
  ];

  return {
    query,
    chart: query.dimension === "时间" ? "line" : "bar",
    points,
    total,
    previous,
    conclusion: `${subject}为 ${fmt(total)}，比前 ${query.days} 天${total >= previous ? "上升" : "下降"} ${formatChange(total, previous, metric.unit).slice(1)}。${detail}`,
    range,
    compareRange: rangeLabel(query.days * 2 - 1, query.days),
    scope: scopeOf(account),
    steps: STEP_NAMES.map((name, i) => ({ name, ms: [1240, 12, 186, 640][i] })),
    sql: sqlFor(query, range),
    followUps,
  };
}

function findMetric(text: string): MetricId | undefined {
  const lower = text.toLowerCase();
  let best: { id: MetricId; length: number } | undefined;
  for (const metric of METRICS) {
    for (const word of [metric.name, ...metric.aliases]) {
      if (lower.includes(word.toLowerCase()) && (!best || word.length > best.length)) {
        best = { id: metric.id, length: word.length };
      }
    }
  }
  return best?.id;
}

function findDimension(text: string): Dimension | undefined {
  if (/趋势|按天|每天|走势/.test(text)) return "时间";
  return (["区域", "渠道", "品类", "商品"] as const).find((d) => text.includes(d));
}

export function suggestionsFor(account: Account): string[] {
  return account.region
    ? [`${account.region}近 7 天 GMV 趋势`, "各渠道转化率对比", "近 30 天各品类退款率"]
    : ["近 7 天 GMV 趋势", "各区域 GMV 对比", "近 30 天各渠道转化率"];
}

/** 原型里的演示问题，每个对应一种回答状态。 */
export function scenariosFor(account: Account): { label: string; question: string }[] {
  const other = account.region === "华南" ? "华东" : "华南";
  return [
    { label: "趋势", question: "近 7 天 GMV 趋势" },
    { label: "对比", question: account.region ? "各渠道 GMV 对比" : "各区域 GMV 对比" },
    { label: "澄清", question: "最近卖得怎么样" },
    { label: "拒答", question: "预测明年的利润" },
    ...(account.region ? [{ label: "无权限", question: `${other}近 7 天 GMV` }] : []),
    { label: "校验失败", question: "演示校验失败：各渠道客单价" },
    { label: "执行出错", question: "演示执行出错：近 7 天访客数" },
  ];
}

export function respond(text: string, account: Account, previous?: Query): Outcome {
  // 只有追问才沿用上一轮的查询条件。
  const last = /^(按|看近|换成|那)/.test(text) ? previous : undefined;
  const suggestions = suggestionsFor(account);
  if (text.includes("执行出错")) {
    return { kind: "error", reason: "查询超过 10 秒仍未返回，已中止。可以稍后重试，或缩小时间范围。", failedStep: "执行查询" };
  }
  if (/预测|利润|明年/.test(text)) {
    return { kind: "rejected", reason: "目前只能查询已发生的经营数据，指标字典里没有“利润”，也不支持预测。这个问题已记录，供后续补充指标参考。", suggestions };
  }

  const mentioned = REGIONS.filter((r) => text.includes(r));
  const region = mentioned.length === 1 ? mentioned[0] : undefined;
  const dimension = findDimension(text) ?? (mentioned.length > 1 ? "区域" : undefined);
  if (account.region) {
    if (mentioned.some((r) => r !== account.region) || dimension === "区域" || /全国|总部|全部区域/.test(text)) {
      return { kind: "denied", reason: `你的账号只能查看${account.region}的数据，无法查询其他区域、跨区域对比或总部汇总。`, suggestions };
    }
  }

  const span = text.match(/(\d+)\s*天/)?.[1];
  if ((span && span !== "7" && span !== "30") || /昨天|今天|本月|上月|上周|本周|今年|去年/.test(text)) {
    return { kind: "rejected", reason: "原型只支持近 7 天和近 30 天两个时间范围。", suggestions };
  }
  const days = span === "30" || text.includes("一个月") ? 30 : span === "7" || text.includes("一周") ? 7 : undefined;
  const metric = findMetric(text);
  if (!metric && /怎么样|卖得|业绩|表现/.test(text)) {
    const base = { dimension: dimension ?? "时间", region, days: days ?? 7 } as const;
    return {
      kind: "clarify",
      question: "“卖得怎么样”可以指几个指标，你想看哪一个？",
      options: (["gmv", "orders", "units"] as const).map((id) => ({
        label: metricOf(id).name,
        hint: metricOf(id).definition,
        query: { ...base, metric: id },
      })),
    };
  }

  const isFollowUp = last && (dimension || days || region);
  if (!metric && !isFollowUp) {
    return { kind: "rejected", reason: "没有识别出可查询的指标。原型只支持预置的几类问法，可以试试下面的问题。", suggestions };
  }

  const query: Query = {
    metric: metric ?? last!.metric,
    dimension: dimension ?? last?.dimension ?? "时间",
    region: region ?? (mentioned.length > 1 ? undefined : last?.region),
    days: days ?? last?.days ?? 7,
  };
  const def = metricOf(query.metric);
  if (!def.dimensions.includes(query.dimension)) {
    return {
      kind: "rejected",
      reason: `${def.name}不能按${query.dimension}拆分，可用维度为${def.dimensions.join("、")}。`,
      suggestions: [`各渠道${def.name}对比`],
    };
  }
  const answer = runQuery(query, account);
  if (text.includes("校验失败")) {
    return { kind: "invalid", answer, reason: "生成的结论里有数字与查询结果不一致，结论已隐藏。下面是原始查询结果。" };
  }
  return { kind: "answer", answer };
}
