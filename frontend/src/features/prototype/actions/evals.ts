/** 效果验证评测的假数据：20 个种子 × 3 类动作。 */

import { REGIONS } from "../catalog";
import type { Kind, Verdict } from "./rules";

export const TRUTHS = ["立即有效", "延迟生效", "无效", "无效但自然回升"] as const;
export type Truth = (typeof TRUTHS)[number];
export const VERDICTS: Verdict[] = ["有效", "无效", "无法判断"];
export const KINDS: Kind[] = ["restock", "budget", "quality"];
export const SEEDS = 20;

export interface EvalCase { id: string; seed: number; kind: Kind; region: string; truth: Truth; verdict: Verdict; note: string }

export const works = (t: Truth) => t === "立即有效" || t === "延迟生效";

// 每类动作 20 例：12 立即有效、4 延迟、2 无效、2 无效但自然回升。
const MIX: Truth[] = [...Array<Truth>(12).fill("立即有效"), ...Array<Truth>(4).fill("延迟生效"), "无效", "无效", "无效但自然回升", "无效但自然回升"];
const ODD: Record<string, [Verdict, string]> = {
  "restock-3": ["无法判断", "后窗口销量 16 件，样本不足"],
  "restock-14": ["无效", "第 5 天才生效，7 天合计净提升 24 个百分点"],
  "restock-19": ["有效", "对照组没有同步回升，自然回升被算作效果"],
  "budget-7": ["无法判断", "同区域其他渠道趋势差异过大，没有对照"],
  "budget-15": ["无效", "第 5 天才生效，净提升 27 个百分点"],
  "quality-5": ["无法判断", "前窗口 8 单，样本不足"],
  "quality-9": ["无效", "对照组退款率同时下降，净下降 8 个百分点"],
  "quality-13": ["无法判断", "没有趋势相近的同类商品"],
  "quality-18": ["有效", "对照组没有同步回落，自然回落被算作效果"],
};

export const CASES: EvalCase[] = Array.from({ length: SEEDS }, (_, i) =>
  KINDS.map((kind, k) => {
    const slot = (i * 7 + k * 5) % SEEDS;
    const truth = MIX[slot];
    const [verdict, note] = ODD[`${kind}-${slot}`] ?? [works(truth) ? "有效" : "无效", ""];
    return { id: `V-${String(i * 3 + k + 1).padStart(2, "0")}`, seed: 9101 + i, kind, region: REGIONS[(i + k) % 4], truth, verdict, note };
  }),
).flat();

export function score(cases: EvalCase[]) {
  const good = cases.filter((c) => works(c.truth));
  const bad = cases.filter((c) => !works(c.truth));
  const n = (xs: EvalCase[], v: Verdict) => xs.filter((c) => c.verdict === v).length;
  return {
    total: cases.length,
    wrong: [n(bad, "有效"), bad.length] as const,
    missed: [n(good, "无效"), good.length] as const,
    unknown: [n(cases, "无法判断"), cases.length] as const,
    right: [n(good, "有效") + n(bad, "无效"), cases.length] as const,
  };
}
