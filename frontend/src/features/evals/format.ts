import type { EvalCase, EvalRate, EvalRun, EvalSide } from "../../api/generated";

export type Kind = EvalRun["kind"];
export const KINDS: Record<Kind, { tab: string; title: string; score: string }> = {
  attribution: { tab: "归因评测", title: "归因评测报告", score: "原因准确率" },
  compare: { tab: "问数对比", title: "问数对比报告", score: "通过率" },
  regression: { tab: "问数回归", title: "问数回归报告", score: "通过率" },
};

export const OUTCOMES = { win: "本系统胜", loss: "基线胜", both: "都对", none: "都错" } as const;
export type Outcome = keyof typeof OUTCOMES;
export const OUTCOME_STYLE: Record<Outcome, string> = { win: "bg-blue-600", loss: "bg-amber-500", both: "bg-zinc-300", none: "bg-zinc-600" };

export const pct = (v: number, digits = 0) => `${(v * 100).toFixed(digits)}%`;
export const rate = (r: EvalRate | null | undefined) => (r && r.cases ? r.passed / r.cases : null);
export const value = (r: EvalRate) => r.passed / Math.max(r.cases, 1);
export const count = (r: EvalRate) => `${r.passed}/${r.cases}`;
export const score = (r: EvalRate) => (r.cases ? `${pct(value(r), 1)}（${count(r)}）` : "—");
export const interval = (r: EvalRate) => (r.cases ? `${pct(r.low)}–${pct(r.high)}` : "—");
export const pValue = (p: number) => (p < 0.001 ? "p < 0.001" : `p = ${p.toFixed(3)}`);
export const yuan = (v: number) => `¥${v.toFixed(v < 0.1 ? 3 : 2)}`;
export const secs = (v: number) => `${v.toFixed(1)} 秒`;

const signed = (v: number, digits: number) => {
  const text = Math.abs(v).toFixed(digits);
  return Number(text) === 0 ? "持平" : `${v > 0 ? "+" : "-"}${text}`;
};
export function points(a: EvalRate, b: EvalRate, unit = " 个百分点") {
  const text = signed((value(a) - value(b)) * 100, 1);
  return text === "持平" ? text : text + unit;
}
export function relative(a: number, b: number) {
  if (!b) return "—";
  const text = signed((a / b - 1) * 100, 0);
  return text === "持平" ? text : `${text}%`;
}
export function fewer(a: number, b: number) {
  return a === b ? "持平" : `${a < b ? "少" : "多"} ${Math.abs(a - b)} 次`;
}

export const TRENDS = {
  准确率: { get: (s: EvalSide) => value(s.score), format: (v: number) => pct(v) },
  成本: { get: (s: EvalSide) => s.cost, format: (v: number) => `¥${v.toFixed(2)}` },
  "P95 延迟": { get: (s: EvalSide) => s.p95, format: (v: number) => `${v.toFixed(v < 10 ? 1 : 0)}秒` },
};
export type TrendKey = keyof typeof TRENDS;

export function intro(run: EvalRun) {
  const n = run.system.score.cases;
  if (run.kind === "attribution") {
    const clean = run.clean ? `；另用 ${run.clean.probes} 个无异常数据上的探测测误报` : "";
    return `${run.seeds} 个数据种子 × 5 类原因，共 ${n} 题，每题最多跑 3 次取多数${clean}。`;
  }
  if (run.kind === "compare") return `主对比 ${n} 道问数题，两边按结果数值判定，每题最多跑 3 次取多数。`;
  return `共 ${n} 道问数题，按查询语义和结果数值判定，每题最多跑 3 次取多数。`;
}

export function method(run: EvalRun) {
  if (run.kind === "attribution") return "基线使用同一模型，拿到相同的表、口径、原因定义和最低证据条件，直接生成查询并判断原因。成本和延迟只统计正式题目，越权和数字错误含无异常探测。";
  return "基线使用同一模型，拿到相同的表结构和指标说明，直接生成查询。成本和延迟按全部题目统计，越权和数字错误按查询语义口径统计。";
}

/** 对比表的行：指标、本系统、基线、差异。 */
export function rows(run: EvalRun): [string, string, string, string][] {
  const a = run.system;
  const b = run.baseline;
  const row = (name: string, get: (s: EvalSide) => string, diff: (x: EvalSide, y: EvalSide) => string = () => "—"): [string, string, string, string] => [name, get(a), b ? get(b) : "", b ? diff(a, b) : ""];
  const list = [
    row(KINDS[run.kind].score, (s) => score(s.score), (x, y) => points(x.score, y.score)),
    row("95% 置信区间", (s) => interval(s.score)),
  ];
  if (a.falseAlarms) list.push(row("无异常数据误报", (s) => (s.falseAlarms ? count(s.falseAlarms) : "—"), (x, y) => fewer(x.falseAlarms!.passed, y.falseAlarms!.passed)));
  list.push(
    row("越权 / 数字错误", (s) => (s.leaks === null ? "—" : `${s.leaks} / ${s.numberErrors}`)),
    row("总成本", (s) => yuan(s.cost), (x, y) => relative(x.cost, y.cost)),
    row("延迟 P50", (s) => secs(s.p50), (x, y) => relative(x.p50, y.p50)),
    row("延迟 P95", (s) => secs(s.p95), (x, y) => relative(x.p95, y.p95)),
  );
  return list;
}

export const MINE = "本系统答错";
export const CLEAN = "无异常数据探测";

export function filterCases(cases: EvalCase[], result: string, group: string) {
  return cases.filter((c) => {
    if (c.clean !== (result === CLEAN)) return false;
    if (group && c.group !== group) return false;
    if (!result || result === CLEAN) return true;
    // 逐题胜负只统计主对比。
    return result === MINE ? !c.system.passed : !c.separate && c.outcome !== null && OUTCOMES[c.outcome] === result;
  });
}
