// 归因结果的结构和展示格式。数值全部由后端计算。

export type AttrMetric = "gmv" | "conversion_rate" | "refund_rate";
export type AttrStatus = "ok" | "unknown" | "insufficient" | "invalid";

export const METRIC_NAMES: Record<AttrMetric, string> = { gmv: "GMV", conversion_rate: "转化率", refund_rate: "退款率" };
export const CAUSES: Record<string, string> = { stockout: "缺货", ad_cut: "投放削减", quality_issue: "商品质量问题", campaign_change: "活动变化", unknown: "原因未确认" };
export const DIM_NAMES: Record<string, string> = { region: "区域", channel: "渠道", category: "品类", product: "商品" };

export interface Breakdown {
  metric: AttrMetric;
  before: number;
  after: number;
  change: number;
  method: string;
  zero: boolean;
  main: string | null;
  factors: { key: string; name: string; value: number; before: string; after: string }[];
  dims: {
    key: string;
    name: string;
    unallocated: number;
    rows: { name: string; before: number | null; after: number | null; value: number; mix: number | null; rate: number | null }[];
  }[];
}

export interface AttrEvidence {
  id: string;
  cause: string;
  causeName: string;
  toolName: string;
  target: string;
  text: string;
  passed: boolean;
  share: number | null;
  checks: { key: string; label: string; passed: boolean }[];
  queryIds?: string[];
  details?: [string, string][];
  table?: string;
}

export interface Attribution<B = unknown> {
  status: AttrStatus;
  metric: AttrMetric;
  period: { start: string; end: string };
  filters: Record<string, string>;
  scope: string;
  cause: string | null;
  causeName: string | null;
  breakdown: Breakdown | null;
  evidence: AttrEvidence[];
  cited: string[];
  hypotheses: { cause: string; name: string; note: string; status: "supported" | "excluded" | "untested" }[];
  calls: { tool: string; name: string; target: Record<string, string>; evidence: string[] }[];
  reason: string;
  headline?: string;
  problem?: string;
  failure?: string;
  maxSteps?: number;
  queryIds?: string[];
  trace?: { name: string; note: string; ms: number; ok: boolean }[];
  /** 以下两项只在巡检保存的结果里出现。 */
  text?: string;
  basis?: B;
}

export interface Launch {
  metric: AttrMetric;
  start: string;
  end: string;
  filters: Record<string, string | undefined>;
}

/** 与后端 launch_text 相同的固定问法。 */
export function launchText({ metric, start, end, filters }: Launch): string {
  const parts = [METRIC_NAMES[metric], `${start} 至 ${end}`];
  for (const d of Object.keys(DIM_NAMES)) if (filters[d]) parts.push(`${DIM_NAMES[d]}=${filters[d]}`);
  return `归因分析：${parts.join("｜")}`;
}

const DAY = 86_400_000;
const ms = (d: string) => Date.parse(`${d}T00:00:00Z`);
export const addDays = (d: string, n: number) => new Date(ms(d) + n * DAY).toISOString().slice(0, 10);
export const span = (from: string, to: string) => Math.round((ms(to) - ms(from)) / DAY) + 1;

export function rangeError(start: string, end: string, first: string | null, last: string, max: number): string | null {
  if (!start || !end) return "请选择开始和结束日期。";
  if (start > end) return "开始日期不能晚于结束日期。";
  if (span(start, end) > max) return `归因时间范围最长 ${max} 天，当前选了 ${span(start, end)} 天。`;
  if (end > last || (first && start < first)) return `可选日期为 ${first ? `${first} 至 ` : "不晚于 "}${last}。`;
  return null;
}

const int = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const sign = (v: number) => (v > 0 ? "+" : v < 0 ? "-" : "");

export const isRatio = (m: string) => m !== "gmv";
export const money = (v: number) => `¥${int.format(Math.round(v))}`;
export const pct = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`;

export function show(v: number | null, m: string) {
  if (v === null) return "无数据";
  return isRatio(m) ? pct(v, 2) : money(v);
}

/** 抹掉舍入后为零的变化。 */
export function clean(v: number, m: string) {
  return Math.abs(v) < (isRatio(m) ? 0.00005 : 0.5) ? 0 : v;
}

export function delta(v: number, m: string, short = false) {
  const x = clean(v, m);
  if (isRatio(m)) return `${sign(x)}${(Math.abs(x) * 100).toFixed(2)}${short ? "pp" : " 个百分点"}`;
  return `${sign(x)}${money(Math.abs(x))}`;
}

export function compact(v: number, m: string, signed = true) {
  if (isRatio(m)) return signed ? delta(v, m, true) : pct(v, 2);
  const abs = Math.abs(v);
  const body = abs >= 10000 ? `${(abs / 10000).toFixed(1)}万` : int.format(Math.round(abs));
  return `${signed ? sign(clean(v, m)) : ""}${body}`;
}

export function change(after: number, before: number, m: string) {
  if (isRatio(m) || !before) return delta(after - before, m);
  const r = (after - before) / before;
  return `${sign(r)}${pct(Math.abs(r))}`;
}

/** 涨红跌绿。 */
export const tone = (v: number, m: string = "gmv") => {
  const x = clean(v, m);
  return x > 0 ? "text-red-600" : x < 0 ? "text-emerald-600" : "text-zinc-500";
};

export const spent = (t: number) => (t < 1000 ? `${t} 毫秒` : `${(t / 1000).toFixed(1)} 秒`);

const TIME = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
/** 按北京时间显示。 */
export const timeText = (iso: string) => TIME.format(new Date(iso));

export interface WaterfallBar {
  name: string;
  low: number;
  high: number;
  value: number;
  kind: "total" | "up" | "down" | "flat";
}

/** 基期 → 各因子贡献 → 本期。波动小于最高值的 40% 时截断纵轴。 */
export function waterfall(b: Breakdown): { bars: WaterfallBar[]; floor: number; top: number } {
  const bars: WaterfallBar[] = [{ name: "基期", low: 0, high: b.before, value: b.before, kind: "total" }];
  let level = b.before;
  let bottom = b.before;
  for (const f of b.factors) {
    const next = level + f.value;
    const v = clean(f.value, b.metric);
    bars.push({ name: f.name, low: Math.min(level, next), high: Math.max(level, next), value: f.value, kind: v > 0 ? "up" : v < 0 ? "down" : "flat" });
    level = next;
    bottom = Math.min(bottom, next);
  }
  bars.push({ name: "本期", low: 0, high: b.after, value: b.after, kind: "total" });
  const top = Math.max(...bars.map((x) => x.high));
  const swing = top - bottom;
  const floor = top > 0 && swing < top * 0.4 ? Math.max(0, bottom - (swing || top * 0.1) * 0.8) : Math.min(0, bottom);
  return { bars, floor, top: top > floor ? top : floor + 1 };
}
