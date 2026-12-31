/** 归因原型的假数据：按区域、渠道、商品生成两期汇总值，再按草案规则拆解和巡检。 */

import { CHANNELS, metricOf, REGIONS, scopeOf, type Account, type Region } from "../catalog";
import {
  addDays, baselineOf, BASE_DAYS, change, count, DATA_END, daysOf, DEFAULT_DAYS, delta, isRatio, lmdi, MAX_DAYS,
  MAX_STEPS, midpoint, MIN_SAMPLES, money, pct, rangeError, rangeText, show, span, type AttrMetric, type Baseline, type Cause,
} from "./calc";

export type Channel = (typeof CHANNELS)[number];

export const PRODUCTS = [
  { name: "降噪耳机", price: 599, share: 0.16, refund: 0.05 },
  { name: "空气炸锅", price: 399, share: 0.17, refund: 0.05 },
  { name: "羊毛大衣", price: 699, share: 0.18, refund: 0.09 },
  { name: "运动鞋", price: 359, share: 0.16, refund: 0.07 },
  { name: "保湿精华", price: 259, share: 0.16, refund: 0.04 },
  { name: "坚果礼盒", price: 109, share: 0.17, refund: 0.03 },
];
/** 新上架商品，基期样本不足，只用于演示“数据不足”。 */
export const NEW_PRODUCT = { name: "便携咖啡机", since: "2026-12-14" };
export const PRODUCT_NAMES = [...PRODUCTS.map((p) => p.name), NEW_PRODUCT.name];

const SCALE: Record<Region, number> = { 华东: 1.5, 华南: 1.2, 华北: 1.0, 西南: 0.8 };
const FLOW: Record<Channel, { visitors: number; cvr: number; aov: number }> = {
  App: { visitors: 3600, cvr: 0.045, aov: 290 },
  小程序: { visitors: 2000, cvr: 0.038, aov: 260 },
  网页: { visitors: 1000, cvr: 0.03, aov: 310 },
};

interface Story {
  cause: Cause;
  channel?: Channel;
  product?: string;
  from: string;
  to: string;
  visitors?: number;
  cvr?: number;
  price?: number;
  units?: number;
  refund?: number;
}

const last = (days: number) => ({ from: addDays(DATA_END, 1 - days), to: DATA_END });
/** 更早的一段历史窗口，用来给每个区域都准备一个示例。 */
const PAST = { from: "2026-11-16", to: "2026-11-22" };

const STORIES: Record<Region, Story[]> = {
  华东: [{ cause: "投放削减", channel: "App", ...last(7), visitors: 0.68, cvr: 0.95, price: 1.03 }, { cause: "原因未确认", ...PAST, cvr: 0.85 }],
  华南: [{ cause: "缺货", product: "降噪耳机", ...last(7), cvr: 0.83, units: 0 }, { cause: "原因未确认", ...PAST, cvr: 0.85 }],
  华北: [{ cause: "商品质量问题", product: "空气炸锅", ...last(14), cvr: 0.95, units: 0.7, refund: 0.31 }, { cause: "原因未确认", ...PAST, cvr: 0.85 }],
  西南: [{ cause: "原因未确认", ...last(7), cvr: 0.8 }, { cause: "活动变化", channel: "小程序", ...PAST, cvr: 0.7, visitors: 0.8 }],
};

interface Pair {
  v0: number; v1: number;
  o0: number; o1: number;
  u0: number; u1: number;
  g0: number; g1: number;
  r0: number; r1: number;
}
interface Cell extends Pair {
  region: Region;
  channel: Channel;
  product: string;
}

const KEYS = ["v0", "v1", "o0", "o1", "u0", "u1", "g0", "g1", "r0", "r1"] as const;
function sum(cells: Pair[]): Pair {
  const out = Object.fromEntries(KEYS.map((k) => [k, 0])) as unknown as Pair;
  for (const c of cells) for (const k of KEYS) out[k] += c[k];
  return out;
}

/** 固定的小幅波动，让未受影响的部分也有涨有跌。 */
const wobble = (i: number, amp = 0.02) => 1 + amp * Math.sin(i * 2.4 + 0.7);

function buildCells(start: string, end: string): Cell[] {
  const days = daysOf(start, end);
  const n = days.length;
  const cells: Cell[] = [];
  REGIONS.forEach((region, ri) => {
    const story = STORIES[region].find((s) => s.from <= end && s.to >= start) ?? { cause: "原因未确认" as Cause, from: start, to: end };
    const hit = days.filter((d) => d >= story.from && d <= story.to).length / n;
    const mix = (f = 1) => 1 + (f - 1) * hit;
    CHANNELS.forEach((channel, ci) => {
      const flow = FLOW[channel];
      const on = !story.channel || story.channel === channel;
      const k = ri * 7 + ci * 3;
      // 原因不可见时，高转化的 App 渠道流量也有流失，让结构变化可见。
      const drift = story.cause === "原因未确认" && story.cvr && channel === "App" ? 0.9 : story.visitors;
      const v0 = flow.visitors * SCALE[region] * n;
      const v1 = v0 * wobble(k) * (on ? mix(drift) : 1);
      const o0 = v0 * flow.cvr;
      const o1 = v1 * flow.cvr * wobble(k + 1, 0.012) * (on ? mix(story.cvr) : 1);
      const priceUp = on ? mix(story.price) : 1;
      const gone = story.product && story.units !== undefined ? PRODUCTS.find((p) => p.name === story.product)! : null;
      // 其他商品的销量随订单变化调整，使商品合计与订单变化一致。
      const keep = gone ? (mix(story.cvr) - (gone.share * mix(story.units))) / (1 - gone.share) : 1;
      PRODUCTS.forEach((p, pi) => {
        const target = gone === p;
        const g0 = o0 * flow.aov * p.share;
        const u0 = g0 / p.price;
        const trend = gone ? o1 / o0 / mix(story.cvr) : o1 / o0;
        const u1 = u0 * trend * (target ? mix(story.units) : keep * wobble(k + pi * 5, 0.03));
        const g1 = u1 * p.price * priceUp * wobble(k + pi, 0.006);
        const refund1 = target && story.refund ? p.refund + (story.refund - p.refund) * hit : p.refund * wobble(k + pi * 2, 0.04);
        // 流量按基期份额摊到商品上，汇总回渠道时不变。
        cells.push({
          region, channel, product: p.name,
          v0: v0 * p.share, v1: v1 * p.share, o0: o0 * p.share, o1: o1 * p.share,
          u0, u1, g0, g1, r0: g0 * p.refund, r1: g1 * refund1,
        });
      });
    });
  });
  return cells;
}

export interface Query {
  metric: AttrMetric;
  start: string;
  end: string;
  region?: Region;
  channel?: Channel;
  product?: string;
  failReview?: boolean;
}

export const recent = (days = DEFAULT_DAYS) => ({ start: addDays(DATA_END, 1 - days), end: DATA_END });

export function scopeText(q: Query) {
  return [q.region ?? "全部区域", q.channel, q.product].filter(Boolean).join(" ");
}
export function periodName(q: Query) {
  const n = span(q.start, q.end);
  return q.end === DATA_END ? `近 ${n} 天` : rangeText(q.start, q.end);
}
const subject = (q: Query) => {
  const name = metricOf(q.metric).name;
  const gap = q.end !== DATA_END || /[A-Za-z]$/.test(scopeText(q)) ? " " : "";
  return `${scopeText(q)}${gap}${periodName(q)}${q.end === DATA_END ? "" : " "}的${q.metric === "gmv" ? ` ${name} ` : name}`;
};
export const questionOf = (q: Query) => `${subject(q)}为什么变化？`;

const pick = (cells: Cell[], q: Partial<Query>) =>
  cells.filter((c) => (!q.region || c.region === q.region) && (!q.channel || c.channel === q.channel) && (!q.product || c.product === q.product));

function ratioOf(p: Pair, m: AttrMetric) {
  return m === "cvr" ? { num0: p.o0, den0: p.v0, num1: p.o1, den1: p.v1 } : { num0: p.r0, den0: p.g0, num1: p.r1, den1: p.g1 };
}
function values(p: Pair, m: AttrMetric): [number, number] {
  if (m === "gmv") return [p.g0, p.g1];
  const r = ratioOf(p, m);
  return [r.den0 ? r.num0 / r.den0 : 0, r.den1 ? r.num1 / r.den1 : 0];
}

export interface Factor { name: string; value: number; before: string; after: string }
export interface Share { name: string; before: number; after: number; value: number; mix?: number; rate?: number }
export interface Dimension { name: string; rows: Share[] }
export interface Breakdown {
  before: number;
  after: number;
  factors: Factor[];
  method: string;
  zero: boolean;
  dims: Dimension[];
}

type DimKey = "region" | "channel" | "product";
const DIM_NAMES: Record<DimKey, string> = { region: "区域", channel: "渠道", product: "商品" };

function groups(cells: Cell[], key: DimKey) {
  const map = new Map<string, Cell[]>();
  for (const c of cells) map.set(c[key], [...(map.get(c[key]) ?? []), c]);
  return [...map].map(([name, list]) => ({ name, total: sum(list) }));
}

function breakdown(cells: Cell[], q: Query): Breakdown {
  const total = sum(cells);
  const [before, after] = values(total, q.metric);
  const keys = (["region", "channel", "product"] as DimKey[]).filter((k) => !q[k] && !(k === "product" && q.metric === "cvr"));
  const bySize = (a: Share, b: Share) => Math.abs(b.value) - Math.abs(a.value);

  if (isRatio(q.metric)) {
    const dims = keys.map((k) => {
      const gs = groups(cells, k);
      const parts = midpoint(gs.map((g) => ratioOf(g.total, q.metric)));
      return { name: DIM_NAMES[k], rows: gs.map((g, i) => ({ name: g.name, before: parts[i].r0, after: parts[i].r1, mix: parts[i].mix, rate: parts[i].rate, value: parts[i].mix + parts[i].rate })) };
    });
    // 瀑布图取结构变化最明显的维度。
    const mixOf = (d: Dimension) => d.rows.reduce((s, r) => s + (r.mix ?? 0), 0);
    const main = [...dims].sort((a, b) => Math.abs(mixOf(b)) - Math.abs(mixOf(a)))[0];
    const weight = q.metric === "cvr" ? "访客占比" : "GMV 占比";
    const factors = main
      ? [
          { name: "结构变化", value: mixOf(main), before: `各${main.name}${weight}`, after: "占比变化的影响" },
          { name: "比率变化", value: main.rows.reduce((s, r) => s + (r.rate ?? 0), 0), before: `各${main.name}自身${metricOf(q.metric).name}`, after: "自身变化的影响" },
        ]
      : [{ name: "比率变化", value: after - before, before: show(before, q.metric), after: show(after, q.metric) }];
    const ordered = main ? [main, ...dims.filter((d) => d !== main)] : dims;
    return {
      before, after, factors, zero: false,
      method: main ? `中点权重法，按${main.name}拆分：结构变化 = ${weight}变化 ×（该组两期比率均值 − 整体水平）；比率变化 = 比率变化 × 两期${weight}均值` : "当前范围没有可再拆分的维度，变化全部来自自身比率",
      dims: ordered.map((d) => ({ ...d, rows: [...d.rows].sort(bySize) })),
    };
  }

  const dims = keys.map((k) => ({
    name: DIM_NAMES[k],
    rows: groups(cells, k).map((g) => ({ name: g.name, before: g.total.g0, after: g.total.g1, value: g.total.g1 - g.total.g0 })).sort(bySize),
  }));
  if (q.product) {
    const p0 = total.u0 ? total.g0 / total.u0 : 0;
    const p1 = total.u1 ? total.g1 / total.u1 : 0;
    const { parts, zero } = lmdi([total.u0, p0], [total.u1, p1]);
    return {
      before, after, zero, dims,
      method: "LMDI 加法分解：GMV = 销量 × 单价",
      factors: [
        { name: "销量", value: parts[0], before: `${count(total.u0)} 件`, after: `${count(total.u1)} 件` },
        { name: "单价", value: parts[1], before: money(p0), after: total.u1 ? money(p1) : "无成交" },
      ],
    };
  }
  const f0 = [total.v0, total.o0 / total.v0, total.g0 / total.o0];
  const f1 = [total.v1, total.o1 / total.v1, total.g1 / total.o1];
  const { parts, zero } = lmdi(f0, f1);
  const fmt = [(v: number) => `${count(v)} 人`, (v: number) => pct(v, 2), money];
  return {
    before, after, zero, dims,
    method: "LMDI 加法分解：GMV = 访客数 × 转化率 × 客单价",
    factors: ["访客数", "转化率", "客单价"].map((name, i) => ({ name, value: parts[i], before: fmt[i](f0[i]), after: fmt[i](f1[i]) })),
  };
}

export type Tool = "库存" | "预算" | "质量反馈" | "活动";
const TABLE_OF: Record<Tool, string> = { 库存: "biz.inventory_daily", 预算: "biz.ad_budgets", 质量反馈: "biz.quality_feedback", 活动: "biz.campaigns" };

export interface Evidence { id: string; tool: Tool; target: string; text: string; supports: boolean; table: string; facts: [string, string][] }
export interface Hypothesis { cause: Cause; guess: string; status: "成立" | "排除" | "未取证"; refs: string[] }
export interface Step { name: string; note?: string; ms: number; ok: boolean }

export type Status = "ok" | "unknown" | "insufficient" | "review_failed";
export interface Analysis {
  query: Query;
  question: string;
  status: Status;
  baseline: Baseline;
  filters: string;
  permission: string;
  result?: Breakdown;
  cause?: Cause;
  conclusion?: string;
  evidence: Evidence[];
  hypotheses: Hypothesis[];
  steps: Step[];
  problem?: string;
}

/** 找出对本次变化影响最大、且方向一致的预埋事件。 */
type Found = { region: Region; story: Story };

function locate(cells: Cell[], q: Query, b: Breakdown): Found | null {
  const diff = b.after - b.before;
  const size = isRatio(q.metric) ? Math.abs(diff) : Math.abs(diff / b.before);
  const floor = q.metric === "gmv" ? 0.05 : q.metric === "cvr" ? 0.002 : 0.005;
  if (size < floor) return null;
  let best: (Found & { effect: number }) | null = null;
  for (const region of REGIONS) for (const story of STORIES[region]) {
    const hit = pick(cells, { region, channel: story.channel, product: q.metric === "cvr" ? undefined : story.product });
    if (!hit.length || q.end < story.from || q.start > story.to) continue;
    if (q.metric === "refund_rate" && !story.refund) continue;
    const t = sum(hit);
    const all = sum(cells);
    const r = ratioOf(t, q.metric);
    const ra = ratioOf(all, q.metric);
    const effect = q.metric === "gmv" ? t.g1 - t.g0 : (r.num1 / r.den1 - r.num0 / r.den0) * (r.den1 / ra.den1);
    if (effect * diff <= 0) continue;
    if (!best || Math.abs(effect) > Math.abs(best.effect)) best = { region, story, effect };
  }
  return best;
}

function investigate(q: Query, found: Found | null, cells: Cell[]) {
  const region = found?.region;
  const where = region ?? q.region ?? "全部区域";
  const story = found?.story ?? null;
  const cause: Cause = story?.cause ?? "原因未确认";
  const n = span(q.start, q.end);
  const scale = region ? SCALE[region] : q.region ? SCALE[q.region] : 4.5;
  const since = story?.from ?? q.start;
  const product = story?.product ?? q.product ?? "降噪耳机";
  const channel = story?.channel ?? q.channel ?? "App";
  const budget = Math.round((FLOW[channel].visitors * scale * 2.2) / 100) * 100;
  const t = sum(pick(cells, { region, channel: story?.channel, product: story?.product }));
  const list: Evidence[] = [];
  const add = (tool: Tool, target: string, supports: boolean, text: string, facts: [string, string][]) => {
    const id = `E${list.length + 1}`;
    list.push({ id, tool, target, supports, text, facts, table: TABLE_OF[tool] });
    return id;
  };

  const check: Record<Exclude<Cause, "原因未确认">, () => string> = {
    缺货: () =>
      cause === "缺货"
        ? add("库存", `${where} ${product}`, true, `${since} 起日终库存为 0，期间没有入库，商品销量${t.u1 ? `下降 ${pct(1 - t.u1 / t.u0)}` : "降为 0"}。`, [["基期日均库存", `${count(420 * scale)} 件`], ["缺货起始", since], ["期间入库", "0 件"], ["基期销量", `${count(t.u0)} 件`], ["本期销量", `${count(t.u1)} 件`]])
        : add("库存", `${where} ${product}`, false, "库存充足，没有出现断货。", [["最低日终库存", `${count(180 * scale)} 件`], ["断货天数", "0 天"]]),
    投放削减: () => {
      if (cause !== "投放削减") return add("预算", `${where} ${channel}`, false, `日预算保持 ${money(budget)}，没有调整。`, [["日预算", money(budget)], ["调整次数", "0 次"]]);
      const cut = Math.round(budget * 0.4);
      return add("预算", `${where} ${channel}`, true, `${since} 起日预算从 ${money(budget)} 降到 ${money(cut)}（-60%），同期该渠道访客数下降 ${pct(1 - t.v1 / t.v0)}。`, [["调整前日预算", money(budget)], ["调整后日预算", money(cut)], ["生效日期", since], ["基期访客数", count(t.v0)], ["本期访客数", count(t.v1)]]);
    },
    商品质量问题: () => {
      const base = Math.max(1, Math.round(n * 0.4 * scale));
      if (cause !== "商品质量问题") return add("质量反馈", `${where} ${product}`, false, `收到 ${base} 条质量反馈，与基期持平。`, [["基期反馈", `${base} 条`], ["本期反馈", `${base} 条`]]);
      const now = base * 9;
      const [r0, r1] = values(t, "refund_rate");
      return add("质量反馈", `${where} ${product}`, true, `质量反馈从 ${base} 条增至 ${now} 条，多数为“使用中出现故障”；该商品退款率从 ${pct(r0)} 升至 ${pct(r1)}。`, [["基期反馈", `${base} 条`], ["本期反馈", `${now} 条`], ["主要问题", "使用中出现故障"], ["平均评分", "4.6 → 2.3"]]);
    },
    活动变化: () => cause === "活动变化"
      ? add("活动", `${where} ${channel}`, true, `“${channel}满减周”于 ${addDays(since, -1)} 结束，本期没有接续活动。`, [["活动", `${channel}满减周`], ["结束日期", addDays(since, -1)], ["本期活动", "无"]])
      : add("活动", where, false, "基期和本期都没有进行中或刚结束的活动。", [["相关活动", "0 个"]]),
  };

  const guess: Record<Exclude<Cause, "原因未确认">, string> = {
    缺货: `${product}可能断货`,
    投放削减: `${channel}渠道投放预算可能被削减`,
    商品质量问题: `${product}可能出现质量问题`,
    活动变化: "基期的促销活动可能已经结束",
  };
  const order: Exclude<Cause, "原因未确认">[] = q.metric === "refund_rate" ? ["商品质量问题", "活动变化"] : ["投放削减", "缺货", "商品质量问题", "活动变化"];
  if (cause !== "原因未确认") order.sort((a, b) => Number(b === cause) - Number(a === cause));
  const limit = cause === "原因未确认" ? order.length : 3;
  const hypotheses: Hypothesis[] = order.map((c, i) =>
    i < limit ? { cause: c, guess: guess[c], status: c === cause ? "成立" : "排除", refs: [check[c]()] } : { cause: c, guess: guess[c], status: "未取证", refs: [] },
  );
  return { cause, evidence: list, hypotheses, story };
}

function conclude(q: Query, b: Breakdown, cause: Cause, found: Found | null) {
  const diff = b.after - b.before;
  const moved = change(b.after, b.before, q.metric).replace(/^[+-]/, "");
  const flat = parseFloat(moved) === 0;
  const head = `${subject(q)}为 ${show(b.after, q.metric)}，${flat ? "与基期基本持平" : `较基期${diff < 0 ? "下降" : "上升"} ${moved}`}。`;
  if (!found) return `${head}变化幅度较小，已查的证据中没有发现异常。`;
  const top = [...b.factors].sort((x, y) => (diff < 0 ? x.value - y.value : y.value - x.value))[0];
  const driver = `影响最大的是${top.name}（${delta(top.value, q.metric)}）。`;
  if (cause === "原因未确认") return `${head}${driver}已核查的证据都无法解释这次变化。`;
  const { region, story } = found;
  const since = story.from;
  const why: Partial<Record<Cause, string>> = {
    投放削减: `主要原因是${region} ${story.channel} 渠道自 ${since} 起削减投放预算，访客随之减少。`,
    活动变化: `主要原因是${region}${story.channel}渠道的满减活动在 ${addDays(since, -1)} 结束。`,
    缺货: `主要原因是${region}的${story.product}自 ${since} 起缺货。`,
    商品质量问题: `主要原因是${region}的${story.product}出现质量问题，${q.metric === "refund_rate" ? "退款集中增加" : "差评增多、销量下滑"}。`,
  };
  return head + driver + (why[cause] ?? "");
}

export function analyze(input: Query, account: Account, question?: string): Analysis {
  const q = { ...input, region: account.region ?? input.region };
  const fresh = q.product === NEW_PRODUCT.name;
  const baseline = baselineOf(q.start, q.end, fresh ? NEW_PRODUCT.since : undefined);
  const filters = [`区域：${q.region ?? "全部"}`, q.channel && `渠道：${q.channel}`, q.product && `商品：${q.product}`].filter(Boolean).join("；");
  const common = { query: q, question: question ?? questionOf(q), baseline, filters, permission: scopeOf(account), evidence: [], hypotheses: [] };
  const steps: Step[] = [{ name: "解析问题", note: `${metricOf(q.metric).name} · ${scopeText(q)}`, ms: 900, ok: true }];

  const short = baseline.samples.filter((s) => s.count < MIN_SAMPLES);
  if (short.length) {
    steps.push({ name: "计算基期", note: "有效样本不足", ms: 200, ok: false });
    return {
      ...common, status: "insufficient", steps,
      problem: `${fresh ? `${NEW_PRODUCT.name}于 ${NEW_PRODUCT.since} 上架，` : ""}基期内${short.map((s) => s.day).join("、")}的有效数据不足 ${MIN_SAMPLES} 天，无法计算可靠的基期，本次不做归因。`,
    };
  }

  const cells = pick(buildCells(q.start, q.end), q);
  const result = breakdown(cells, q);
  const found = locate(cells, q, result);
  const { cause, evidence, hypotheses } = investigate(q, found, cells);
  steps.push(
    { name: "计算基期", note: `前 ${BASE_DAYS / 7} 周，剔除 ${baseline.excluded.length} 天`, ms: 300, ok: true },
    { name: "拆解变化", note: isRatio(q.metric) ? "中点权重法" : "LMDI", ms: 400, ok: true },
    { name: "列出假设", note: `${hypotheses.length} 条`, ms: 2600, ok: true },
    ...evidence.map((e, i) => ({ name: `取证 ${i + 1}/${MAX_STEPS}：${e.tool}`, note: `${e.id} ${e.supports ? "支持" : "不支持"}`, ms: 1500 + i * 200, ok: true })),
    { name: "推断原因", ms: 2400, ok: true },
    { name: "校验数字", ms: 100, ok: true },
  );
  if (q.failReview) {
    steps.push(
      { name: "复核推理", note: "结论缺少证据支撑", ms: 2100, ok: false },
      { name: "重新推断", note: "第 1 次重试", ms: 2500, ok: true },
      { name: "复核推理", note: "仍未通过", ms: 2000, ok: false },
    );
    return { ...common, status: "review_failed", result, steps, problem: "推断出的原因缺少足够的证据支撑，重试一次后仍未通过复核。下面只展示由代码计算的拆解结果。" };
  }
  steps.push({ name: "复核推理", note: "通过", ms: 1900, ok: true });
  return { ...common, status: cause === "原因未确认" ? "unknown" : "ok", result, cause, conclusion: conclude(q, result, cause, found), evidence, hypotheses, steps };
}

export type Parsed = { query: Query } | { error: "rejected" | "forbidden"; text: string };

/** 用关键词模拟意图解析。 */
export function parse(text: string, account: Account, prev?: Query): Parsed {
  const follow = /^(那|换成|改成|再看|只看)/.test(text) ? prev : undefined;
  const metric: AttrMetric | undefined = /退款率|退货率/.test(text) ? "refund_rate" : /转化/.test(text) ? "cvr" : /gmv|成交|销售|卖得|业绩/i.test(text) ? "gmv" : follow?.metric;
  if (!metric) return { error: "rejected", text: "目前只支持对 GMV、转化率和退款率做归因。" };
  const regions = REGIONS.filter((r) => text.includes(r));
  if (account.region && (regions.some((r) => r !== account.region) || /全国|全部区域|各区域|总部/.test(text))) {
    return { error: "forbidden", text: `当前账号只能查看${account.region}的数据。` };
  }
  const m = text.match(/(\d+)\s*天/);
  const days = m ? Number(m[1]) : /两周|二周/.test(text) ? 14 : /月|季度/.test(text) ? 30 : /昨天/.test(text) ? 1 : DEFAULT_DAYS;
  const range = !m && follow && !/周|月|昨天/.test(text) ? { start: follow.start, end: follow.end } : recent(Math.max(days, 1));
  if (days > MAX_DAYS) return { error: "rejected", text: `归因时间范围最长 ${MAX_DAYS} 天，请缩短后重试。` };
  const channel = CHANNELS.find((c) => text.toLowerCase().includes(c.toLowerCase())) ?? follow?.channel;
  const product = PRODUCT_NAMES.find((p) => text.includes(p)) ?? (metric === "cvr" ? undefined : follow?.product);
  if (metric === "cvr" && product) return { error: "rejected", text: "转化率只统计到区域和渠道，不能按商品归因。" };
  const error = rangeError(range.start, range.end);
  if (error) return { error: "rejected", text: error };
  return { query: { metric, ...range, region: account.region ?? regions[0] ?? follow?.region, channel, product } };
}

/** 每个账号的预置示例。区域账号的示例都限定在本区域。 */
export function examples(account: Account): { label: string; query: Query }[] {
  const r = account.region;
  const at = (region: Region, metric: AttrMetric, extra: Partial<Query> = {}): Query => ({ metric, ...recent(), region, ...extra });
  const past = { start: PAST.from, end: PAST.to };
  const own: Record<Region, Query> = {
    华东: at("华东", "gmv"),
    华南: at("华南", "gmv", { product: "降噪耳机" }),
    华北: at("华北", "refund_rate"),
    西南: at("西南", "gmv", { ...past, channel: "小程序" }),
  };
  const home = r ?? "华东";
  return [
    { label: "正常", query: own[home] },
    { label: "原因未确认", query: r && r !== "西南" ? at(r, "cvr", past) : at("西南", "cvr") },
    { label: "数据不足", query: at(home, "gmv", { product: NEW_PRODUCT.name }) },
    { label: "复核失败", query: { ...(r ? own[r] : at("华南", "gmv")), failReview: true } },
  ];
}

export function presets(account: Account): Query[] {
  const [first, second] = examples(account);
  if (account.region) {
    const other: AttrMetric = first.query.metric === "gmv" ? "refund_rate" : "gmv";
    return [first.query, second.query, { metric: other, ...recent(14), region: account.region }];
  }
  return [
    first.query,
    { metric: "gmv", ...recent(), region: "华南", product: "降噪耳机" },
    { metric: "refund_rate", ...recent(), region: "华北" },
    second.query,
    { metric: "gmv", ...recent() },
  ];
}

export const RULES = {
  region: { label: "区域 GMV", rate: 0.15, amount: 50000 },
  channel: { label: "区域内渠道 GMV", rate: 0.2, amount: 30000 },
  product: { label: "区域内商品 GMV", rate: 0.35, amount: 10000 },
  refund: { label: "区域内商品退款率", rate: 0.1, amount: 3000 },
};
export type RuleKey = keyof typeof RULES;
export const ruleText = (k: RuleKey) =>
  k === "refund" ? `升 ≥${RULES[k].rate * 100} 个百分点且多退 ≥${money(RULES[k].amount)}` : `降 ≥${RULES[k].rate * 100}% 且 ≥${RULES[k].amount / 10000} 万`;

export interface Signal { id: string; rule: RuleKey; target: string; before: number; after: number; impact: number; query: Query }
export interface AnomalyEvent { id: string; region: Region; title: string; signals: Signal[]; impact: number; query: Query; cause: Cause }

const EVENT_IDS: Record<Region, string> = { 华东: "east", 华南: "south", 华北: "north", 西南: "southwest" };

function detect(): AnomalyEvent[] {
  const range = recent();
  const cells = buildCells(range.start, range.end);
  const events: AnomalyEvent[] = [];
  for (const region of REGIONS) {
    const mine = pick(cells, { region });
    const signals: Signal[] = [];
    const gmv = (rule: RuleKey, target: string, t: Pair, extra: Partial<Query>) => {
      const drop = t.g0 - t.g1;
      if (drop >= RULES[rule].amount && drop / t.g0 >= RULES[rule].rate) {
        signals.push({ id: `${rule}-${target}`, rule, target, before: t.g0, after: t.g1, impact: drop, query: { metric: "gmv", ...range, region, ...extra } });
      }
    };
    gmv("region", region, sum(mine), {});
    for (const g of groups(mine, "channel")) gmv("channel", g.name, g.total, { channel: g.name as Channel });
    for (const g of groups(mine, "product")) {
      gmv("product", g.name, g.total, { product: g.name });
      const [r0, r1] = values(g.total, "refund_rate");
      const extra = (r1 - r0) * g.total.g1;
      if (r1 - r0 >= RULES.refund.rate && extra >= RULES.refund.amount) {
        signals.push({ id: `refund-${g.name}`, rule: "refund", target: g.name, before: r0, after: r1, impact: extra, query: { metric: "refund_rate", ...range, region, product: g.name } });
      }
    }
    if (!signals.length) continue;
    const lead = signals.find((s) => s.rule === "refund") ?? signals[0];
    const what = lead.rule === "refund" ? `${lead.target}退款率上升` : lead.rule === "region" ? " GMV 下降" : `${lead.target} GMV 下降`;
    // 上下级信号的金额有重叠：有区域级信号时取它，否则取最大的一项。
    const impact = signals.find((x) => x.rule === "region")?.impact ?? Math.max(...signals.map((x) => x.impact));
    events.push({ id: EVENT_IDS[region], region, title: `${region}${what}`, signals, impact, query: lead.query, cause: STORIES[region][0].cause });
  }
  return events.sort((a, b) => b.impact - a.impact);
}

const EVENTS = detect();
export const eventsFor = (account: Account) => EVENTS.filter((e) => !account.region || e.region === account.region);
