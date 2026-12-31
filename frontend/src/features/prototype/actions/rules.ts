/** 行动闭环的固定规则。原型在前端计算，正式实现由后端负责。 */

export const ROOT = "/prototype/actions";
export const START = "2026-12-30";
export const MAX_STEP = 14;
export const MAX_TOTAL = 60;
export const MAX_CONTROLS = 3;

const DAY = 86_400_000;
export const shift = (d: string, n: number) => new Date(Date.parse(`${d}T00:00:00Z`) + n * DAY).toISOString().slice(0, 10);
export const between = (from: string, to: string) => Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / DAY);

export type Kind = "restock" | "budget" | "quality";
export interface Action {
  cause: "缺货" | "投放削减" | "商品质量问题";
  name: string;
  object: string;
  metric: string;
  unit: string;
  days: number;
  /** 净变化门槛，退款率按下降幅度计。 */
  goal: number;
  min: number;
  ratio: boolean;
}

export const ACTIONS: Record<Kind, Action> = {
  restock: { cause: "缺货", name: "补货", object: "商品", metric: "销量", unit: "件", days: 7, goal: 0.3, min: 20, ratio: false },
  budget: { cause: "投放削减", name: "恢复预算", object: "区域内渠道", metric: "访客数", unit: "访客", days: 7, goal: 0.3, min: 500, ratio: false },
  quality: { cause: "商品质量问题", name: "排查质量", object: "商品", metric: "退款率", unit: "单", days: 14, goal: 0.1, min: 10, ratio: true },
};

export const kindOf = (cause: string | undefined) => (Object.keys(ACTIONS) as Kind[]).find((k) => ACTIONS[k].cause === cause);

export const goalText = (k: Kind) => (ACTIONS[k].ratio ? "退款率净下降 ≥ 10 个百分点" : `${ACTIONS[k].metric}净提升 ≥ 30 个百分点`);
export const sampleText = (k: Kind) => (ACTIONS[k].ratio ? "前后窗口各 ≥ 10 单" : `后窗口 ≥ ${ACTIONS[k].min} ${ACTIONS[k].unit}`);

/** 干预从确认当天开始，前后窗口等长。 */
export function windows(k: Kind, start: string) {
  const n = ACTIONS[k].days;
  return { preFrom: shift(start, -n), preTo: shift(start, -1), postFrom: start, postTo: shift(start, n - 1), due: shift(start, n) };
}

export interface Group { name: string; pre: number; post: number; preOrders?: number; postOrders?: number; gap?: number }
export type Verdict = "有效" | "无效" | "无法判断";
export interface Outcome { verdict: Verdict; reason: string; treated: number | null; control: number | null; net: number | null; pooled: Group | null }

const EPS = 1e-9;

/** 多个对照合并为一组：计数直接相加，退款率按订单数加权。 */
export function pool(k: Kind, controls: Group[]): Group | null {
  if (!controls.length) return null;
  const sum = (f: (g: Group) => number) => controls.reduce((s, g) => s + f(g), 0);
  if (!ACTIONS[k].ratio) return { name: "对照组合计", pre: sum((g) => g.pre), post: sum((g) => g.post) };
  const a = sum((g) => g.preOrders ?? 0);
  const b = sum((g) => g.postOrders ?? 0);
  return { name: "对照组合计", pre: sum((g) => g.pre * (g.preOrders ?? 0)) / a, post: sum((g) => g.post * (g.postOrders ?? 0)) / b, preOrders: a, postOrders: b };
}

export function moved(k: Kind, g: Group): number | null {
  if (ACTIONS[k].ratio) return g.post - g.pre;
  return g.pre > 0 ? g.post / g.pre - 1 : null;
}

/** 双重差分：处理组变化减去对照组变化。 */
export function judge(k: Kind, t: Group, controls: Group[]): Outcome {
  const a = ACTIONS[k];
  const pooled = pool(k, controls.slice(0, MAX_CONTROLS));
  const treated = moved(k, t);
  const control = pooled && moved(k, pooled);
  const unknown = (reason: string): Outcome => ({ verdict: "无法判断", reason, treated, control, net: null, pooled });
  if (!pooled) return unknown("同区域内没有找到未被干预、且异常前 4 周趋势相近的同类对象，缺少对照组。");
  if (a.ratio) {
    const [x, y] = [t.preOrders ?? 0, t.postOrders ?? 0];
    if (x < a.min || y < a.min) return unknown(`样本不足：前窗口 ${x} 单、后窗口 ${y} 单，前后窗口各需至少 ${a.min} 单。`);
  } else {
    if (t.post < a.min) return unknown(`样本不足：后窗口${a.metric} ${t.post} ${a.unit}，至少需要 ${a.min} ${a.unit}。`);
    if (treated === null || control === null) return unknown(`前窗口${a.metric}为 0，无法计算相对变化。`);
  }
  const net = treated! - control!;
  const gain = a.ratio ? -net : net;
  const ok = gain >= a.goal - EPS;
  const word = a.ratio ? "净下降" : "净提升";
  return { verdict: ok ? "有效" : "无效", reason: `${a.metric}${word} ${pp(gain, false)}，${ok ? "达到" : "未达到"} ${a.goal * 100} 个百分点的门槛。`, treated, control, net, pooled };
}

const sign = (v: number) => (v > 0 ? "+" : v < 0 ? "-" : "");
const round1 = (v: number) => Math.round(v * 1000) / 10 || 0;
export const pp = (v: number, signed = true) => `${signed ? sign(round1(v)) : round1(v) < 0 ? "-" : ""}${Math.abs(round1(v))} 个百分点`;
export const shortPp = (v: number) => `${sign(round1(v))}${Math.abs(round1(v))}pp`;
export const rel = (v: number) => `${sign(round1(v))}${Math.abs(round1(v))}%`;
export const changeText = (k: Kind, v: number | null) => (v === null ? "—" : ACTIONS[k].ratio ? shortPp(v) : rel(v));
export const amount = (k: Kind, v: number) => (ACTIONS[k].ratio ? `${(v * 100).toFixed(1)}%` : `${v.toLocaleString("zh-CN")} ${ACTIONS[k].unit}`);

/** 时钟最晚能推进到的日期。 */
export const LAST_DAY = shift(START, MAX_TOTAL);
export const tooLate = (k: Kind, start: string) => windows(k, start).due > LAST_DAY;

export function stepError(days: number, used: number): string | null {
  const left = MAX_TOTAL - used;
  if (left <= 0) return `累计已推进 ${MAX_TOTAL} 天，达到上限。`;
  if (!Number.isInteger(days) || days < 1 || days > MAX_STEP) return `每次可推进 1–${MAX_STEP} 天。`;
  if (days > left) return `累计最多推进 ${MAX_TOTAL} 天，还剩 ${left} 天。`;
  return null;
}
