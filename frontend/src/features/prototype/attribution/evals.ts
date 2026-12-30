/** 评测报告的假数据。汇总数字全部由逐题结果算出，保证前后一致。 */

import { REGIONS } from "../catalog";
import { CAUSES, type Cause } from "./calc";

export interface EvalCase { id: string; seed: number; question: string; truth: Cause; ours: Cause; base: Cause; votes: number; note?: string }

const SEEDS = [101, 202, 303, 404, 505];
const ASK: Record<Cause, (r: string) => string> = {
  缺货: (r) => `${r}降噪耳机近 7 天 GMV 为什么下降？`,
  投放削减: (r) => `${r} App 近 7 天 GMV 为什么下降？`,
  商品质量问题: (r) => `${r}近 7 天退款率为什么上升？`,
  活动变化: (r) => `${r}小程序近 7 天转化率为什么下降？`,
  原因未确认: (r) => `${r}近 7 天转化率为什么下降？`,
};
const WRONG: Record<Cause, [Cause, string]> = {
  缺货: ["原因未确认", "只在周末断货两天，证据被判为不足"],
  投放削减: ["活动变化", "同期有活动结束，误判为活动变化"],
  商品质量问题: ["原因未确认", "质量反馈较少，未达到确认门槛"],
  活动变化: ["投放削减", "活动结束后投放花费同步下降，误判为投放削减"],
  原因未确认: ["活动变化", "把影响很小的活动结束当成主因"],
};

// 每轮答错的题号，按严重程度排列，后一轮只保留前面几道。
const OURS_MISS = [23, 13, 17, 8, 21, 3, 14, 19, 6, 11];
const BASE_MISS = [4, 9, 13, 18, 24, 2, 7, 11, 16, 20, 22, 5];

function cases(miss: number): EvalCase[] {
  return SEEDS.flatMap((seed, si) => CAUSES.map((truth, ci) => {
    const i = si * CAUSES.length + ci;
    const wrong = OURS_MISS.slice(0, miss).includes(i);
    return {
      id: `attr-${String(i + 1).padStart(2, "0")}`, seed, truth,
      question: ASK[truth](REGIONS[(si + ci) % 4]),
      ours: wrong ? WRONG[truth][0] : truth,
      base: BASE_MISS.includes(i) ? WRONG[truth][0] : truth,
      votes: wrong || i % 6 === 0 ? 2 : 3,
      note: wrong ? WRONG[truth][1] : undefined,
    };
  }));
}

export interface Side { passed: number; cost: number; p50: number; p95: number; falseAlarms: number }
export interface EvalRun { version: string; date: string; change: string; cases: EvalCase[]; ours: Side; base: Side }

export const CLEAN_RUNS = 10;
const passed = (list: EvalCase[], side: "ours" | "base") => list.filter((c) => c[side] === c.truth).length;

export const RUNS: EvalRun[] = ([
  ["attr-1", "12-02", "首版取证流程", 10, 1.92, 21.4, 48.0, 3],
  ["attr-2", "12-09", "加入假设清单", 8, 1.74, 18.6, 41.5, 2],
  ["attr-3", "12-16", "加入复核与重试", 6, 1.88, 20.2, 44.1, 1],
  ["attr-4", "12-23", "调整活动取证窗口", 4, 1.61, 16.8, 36.2, 1],
  ["attr-5", "12-30", "收紧原因确认门槛", 3, 1.52, 15.3, 33.7, 0],
] as const).map(([version, date, change, miss, cost, p50, p95, falseAlarms]) => {
  const list = cases(miss);
  return {
    version, date, change, cases: list,
    ours: { passed: passed(list, "ours"), cost, p50, p95, falseAlarms },
    base: { passed: passed(list, "base"), cost: 2.46, p50: 24.8, p95: 52.3, falseAlarms: 4 },
  };
});

export function byCause(list: EvalCase[], side: "ours" | "base") {
  return CAUSES.map((cause) => {
    const actual = list.filter((c) => c.truth === cause).length;
    const predicted = list.filter((c) => c[side] === cause).length;
    const hit = list.filter((c) => c.truth === cause && c[side] === cause).length;
    return { cause, actual, predicted, hit, precision: predicted ? hit / predicted : null, recall: hit / actual };
  });
}

export function outcome(c: EvalCase) {
  const a = c.ours === c.truth;
  const b = c.base === c.truth;
  return a && b ? "都对" : a ? "本系统胜" : b ? "基线胜" : "都错";
}

/** Wilson 95% 置信区间。 */
export function wilson(k: number, n: number): [number, number] {
  const z = 1.96;
  const p = k / n;
  const d = 1 + (z * z) / n;
  const mid = (p + (z * z) / (2 * n)) / d;
  const half = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d;
  return [mid - half, mid + half];
}

/** 精确 McNemar 双侧检验。 */
export function mcnemar(a: number, b: number) {
  const n = a + b;
  let term = 0.5 ** n;
  let tail = term;
  for (let i = 1; i <= Math.min(a, b); i++) {
    term = (term * (n - i + 1)) / i;
    tail += term;
  }
  return Math.min(1, 2 * tail);
}
