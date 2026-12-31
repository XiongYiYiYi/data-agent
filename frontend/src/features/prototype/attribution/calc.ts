/** 原型用的拆解、日期和格式函数。正式实现由后端计算。 */

import { formatValue } from "../format";

export type AttrMetric = "gmv" | "cvr" | "refund_rate";
export const ATTR_METRICS: AttrMetric[] = ["gmv", "cvr", "refund_rate"];

export const CAUSES = ["缺货", "投放削减", "商品质量问题", "活动变化", "原因未确认"] as const;
export type Cause = (typeof CAUSES)[number];

export const DATA_START = "2026-10-01";
export const DATA_END = "2026-12-29";
export const DEFAULT_DAYS = 7;
export const MAX_DAYS = 14;
export const BASE_DAYS = 28;
export const MIN_SAMPLES = 2;
export const MAX_STEPS = 6;
/** 已知异常日，计算基期时剔除。 */
export const KNOWN_ANOMALIES = ["2026-12-11", "2026-12-12"];

const DAY = 86_400_000;
const ms = (d: string) => Date.parse(`${d}T00:00:00Z`);
export const addDays = (d: string, n: number) => new Date(ms(d) + n * DAY).toISOString().slice(0, 10);
export const span = (from: string, to: string) => Math.round((ms(to) - ms(from)) / DAY) + 1;
export const daysOf = (from: string, to: string) => Array.from({ length: Math.max(0, span(from, to)) }, (_, i) => addDays(from, i));
const WEEK = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
export const weekday = (d: string) => (new Date(ms(d)).getUTCDay() + 6) % 7;
export const rangeText = (from: string, to: string) => (from === to ? from : `${from} 至 ${to}`);

export interface Baseline {
  from: string;
  to: string;
  excluded: string[];
  samples: { day: string; count: number }[];
}

export function baselineOf(start: string, end: string, available = DATA_START): Baseline {
  const from = addDays(start, -BASE_DAYS);
  const to = addDays(start, -1);
  const all = daysOf(from, to);
  const valid = all.filter((d) => d >= available && !KNOWN_ANOMALIES.includes(d));
  const used = [...new Set(daysOf(start, end).map(weekday))].sort();
  return {
    from,
    to,
    excluded: all.filter((d) => KNOWN_ANOMALIES.includes(d)),
    samples: used.map((w) => ({ day: WEEK[w], count: valid.filter((d) => weekday(d) === w).length })),
  };
}

export function rangeError(start: string, end: string): string | null {
  if (!start || !end) return "请选择开始和结束日期。";
  if (start > end) return "开始日期不能晚于结束日期。";
  if (span(start, end) > MAX_DAYS) return `归因时间范围最长 ${MAX_DAYS} 天，当前选了 ${span(start, end)} 天。`;
  if (start < DATA_START || end > DATA_END) return `可选日期为 ${rangeText(DATA_START, DATA_END)}。`;
  return null;
}

const product = (xs: number[]) => xs.reduce((a, b) => a * b, 1);

/** LMDI 加法分解。任一因子为零时，变化全部记在第一个因子（访客数或销量）。 */
export function lmdi(before: number[], after: number[]): { parts: number[]; zero: boolean } {
  const v0 = product(before);
  const v1 = product(after);
  if ([...before, ...after].some((x) => !(x > 0))) return { parts: before.map((_, i) => (i === 0 ? v1 - v0 : 0)), zero: true };
  const weight = Math.abs(v1 - v0) < 1e-9 ? v0 : (v1 - v0) / (Math.log(v1) - Math.log(v0));
  return { parts: before.map((x, i) => weight * Math.log(after[i] / x)), zero: false };
}

export interface RatioPart {
  num0: number;
  den0: number;
  num1: number;
  den1: number;
}

/** 中点权重：结构变化用两期比率均值（相对整体水平）加权，比率变化用两期权重均值加权。 */
export function midpoint(parts: RatioPart[]) {
  const d0 = parts.reduce((s, p) => s + p.den0, 0);
  const d1 = parts.reduce((s, p) => s + p.den1, 0);
  // 减去整体水平不改变结构变化的合计，只让各组的方向更直观。
  const center = d0 && d1 ? (parts.reduce((s, p) => s + p.num0, 0) / d0 + parts.reduce((s, p) => s + p.num1, 0) / d1) / 2 : 0;
  return parts.map((p) => {
    const w0 = d0 ? p.den0 / d0 : 0;
    const w1 = d1 ? p.den1 / d1 : 0;
    const r0 = p.den0 ? p.num0 / p.den0 : p.den1 ? p.num1 / p.den1 : 0;
    const r1 = p.den1 ? p.num1 / p.den1 : r0;
    return { w0, w1, r0, r1, mix: (w1 - w0) * ((r0 + r1) / 2 - center), rate: (r1 - r0) * ((w0 + w1) / 2) };
  });
}

const int = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const sign = (v: number) => (v > 0 ? "+" : v < 0 ? "-" : "");

export const isRatio = (m: AttrMetric) => m !== "gmv";
export const money = (v: number) => `¥${int.format(Math.round(v))}`;
export const count = (v: number) => int.format(Math.round(v));
export const pct = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`;

export function show(v: number, m: AttrMetric) {
  return isRatio(m) ? formatValue(v, "ratio") : money(v);
}

/** 抹掉舍入后为零的变化，避免出现“−¥0”。 */
export function clean(v: number, m: AttrMetric) {
  return Math.abs(v) < (isRatio(m) ? 0.00005 : 0.5) ? 0 : v;
}

export function delta(v: number, m: AttrMetric, short = false) {
  const x = clean(v, m);
  if (isRatio(m)) return `${sign(x)}${(Math.abs(x) * 100).toFixed(2)}${short ? "pp" : " 个百分点"}`;
  return `${sign(x)}${money(Math.abs(x))}`;
}

export function compact(v: number, m: AttrMetric, signed = true) {
  if (isRatio(m)) return signed ? delta(v, m, true) : pct(v, 2);
  const abs = Math.abs(v);
  const body = abs >= 10000 ? `${(abs / 10000).toFixed(1)}万` : int.format(Math.round(abs));
  return `${signed ? sign(clean(v, m)) : ""}${body}`;
}

export function change(after: number, before: number, m: AttrMetric) {
  if (isRatio(m)) return delta(after - before, m);
  if (!before) return delta(after - before, m);
  const r = (after - before) / before;
  return `${sign(r)}${pct(Math.abs(r))}`;
}

export const tone = (v: number, m: AttrMetric = "gmv") => {
  const x = clean(v, m);
  return x > 0 ? "text-red-600" : x < 0 ? "text-emerald-600" : "text-zinc-500";
};
