import { Check, Lock, X } from "lucide-react";
import { lazy, Suspense, useState } from "react";

import type { Account } from "../catalog";
import { CAUSES, pct } from "./calc";
import { byCause, CLEAN_RUNS, mcnemar, outcome, RUNS, wilson, type EvalRun } from "./evals";
import { Panel, Segmented } from "./ui";

const Trend = lazy(() => import("./Trend"));

const TRENDS = {
  准确率: { get: (r: EvalRun, s: "ours" | "base") => r[s].passed / r.cases.length, format: (v: number) => pct(v, 0) },
  成本: { get: (r: EvalRun, s: "ours" | "base") => r[s].cost, format: (v: number) => `¥${v.toFixed(1)}` },
  "P95 延迟": { get: (r: EvalRun, s: "ours" | "base") => r[s].p95, format: (v: number) => `${Math.round(v)}秒` },
};
type TrendKey = keyof typeof TRENDS;
const OUTCOMES = ["本系统胜", "基线胜", "都对", "都错"] as const;
const OUTCOME_STYLE = { 本系统胜: "bg-blue-600", 基线胜: "bg-amber-500", 都对: "bg-zinc-300", 都错: "bg-zinc-600" };
const select = "rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";

function Meter({ label, value, base }: { label: string; value: number | null; base: number | null }) {
  return (
    <div className="min-w-0 space-y-1">
      <div className="flex items-baseline justify-between gap-1 text-xs">
        <span><span className="mr-2 text-zinc-500 sm:hidden">{label}</span><span className="text-sm font-medium tabular-nums">{value === null ? "—" : pct(value, 0)}</span></span>
        <span className="text-zinc-400 tabular-nums">基线 {base === null ? "—" : pct(base, 0)}</span>
      </div>
      <div className="relative h-2 rounded-full bg-zinc-100">
        <div className="h-full rounded-full bg-blue-600" style={{ width: `${(value ?? 0) * 100}%` }} />
        {base !== null && <div className="absolute -top-0.5 h-3 w-0.5 -translate-x-1/2 bg-zinc-700" style={{ left: `${base * 100}%` }} />}
      </div>
    </div>
  );
}

function Verdict({ ok, text }: { ok: boolean; text: string }) {
  return (
    <span className={`inline-flex items-center gap-1 ${ok ? "text-zinc-700" : "font-medium text-rose-700"}`}>
      {ok ? <Check size={13} className="shrink-0 text-blue-600" aria-label="正确" /> : <X size={13} className="shrink-0" aria-label="错误" />}{text}
    </span>
  );
}

function Details({ run }: { run: EvalRun }) {
  const [result, setResult] = useState("");
  const [cause, setCause] = useState("");
  const list = run.cases.filter((c) => (!result || (result === "本系统答错" ? c.ours !== c.truth : outcome(c) === result)) && (!cause || c.truth === cause));
  return (
    <Panel title="逐题明细" extra={
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员可见</span>
        <select aria-label="按结果筛选" className={select} value={result} onChange={(e) => setResult(e.target.value)}>
          <option value="">全部结果</option>{["本系统答错", ...OUTCOMES].map((o) => <option key={o}>{o}</option>)}
        </select>
        <select aria-label="按真实原因筛选" className={select} value={cause} onChange={(e) => setCause(e.target.value)}>
          <option value="">全部原因</option>{CAUSES.map((c) => <option key={c}>{c}</option>)}
        </select>
      </div>
    }>
      <div className="hidden grid-cols-[4.5rem_1fr_7rem_8rem_8rem_4rem] gap-3 border-b border-zinc-200 pb-2 text-xs text-zinc-500 md:grid">
        {["编号", "题目", "真实原因", "本系统", "基线", "种子"].map((h) => <span key={h}>{h}</span>)}
      </div>
      {list.length === 0 && <p className="py-6 text-center text-zinc-400">没有符合条件的题目</p>}
      <ul aria-label="逐题明细列表" className="divide-y divide-zinc-100">
        {list.map((c) => (
          <li key={c.id} className="grid grid-cols-2 gap-x-3 gap-y-1 py-2.5 md:grid-cols-[4.5rem_1fr_7rem_8rem_8rem_4rem]">
            <span className="font-mono text-xs leading-5 text-zinc-500">{c.id}</span>
            <span className="order-first col-span-2 md:order-none md:col-span-1">{c.question}{c.note && <span className="block text-xs text-rose-700">{c.note}</span>}</span>
            <span><span className="text-xs text-zinc-400 md:hidden">真实 </span>{c.truth}</span>
            <span><span className="text-xs text-zinc-400 md:hidden">本系统 </span><Verdict ok={c.ours === c.truth} text={c.ours} /><span className="ml-1 text-xs text-zinc-400">{c.votes}/3</span></span>
            <span><span className="text-xs text-zinc-400 md:hidden">基线 </span><Verdict ok={c.base === c.truth} text={c.base} /></span>
            <span className="hidden text-zinc-500 tabular-nums md:block">{c.seed}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

export function EvalReport({ account }: { account: Account }) {
  const [version, setVersion] = useState(RUNS.at(-1)!.version);
  const [trend, setTrend] = useState<TrendKey>("准确率");
  const index = RUNS.findIndex((r) => r.version === version);
  const run = RUNS[index];
  const prev = RUNS[index - 1];
  const n = run.cases.length;
  const { ours, base } = run;
  const tally = OUTCOMES.map((o) => ({ o, k: run.cases.filter((c) => outcome(c) === o).length }));
  const p = mcnemar(tally[0].k, tally[1].k);
  const ci = (k: number) => wilson(k, n).map((v) => pct(v, 0)).join("–");
  const rows: [string, string, string, string][] = [
    ["原因准确率", `${pct(ours.passed / n, 0)}（${ours.passed}/${n}）`, `${pct(base.passed / n, 0)}（${base.passed}/${n}）`, `${ours.passed >= base.passed ? "+" : "-"}${Math.abs(Math.round(((ours.passed - base.passed) / n) * 100))} 个百分点`],
    ["95% 置信区间", ci(ours.passed), ci(base.passed), "—"],
    ["无异常数据误报", `${ours.falseAlarms}/${CLEAN_RUNS}`, `${base.falseAlarms}/${CLEAN_RUNS}`, `少 ${base.falseAlarms - ours.falseAlarms} 次`],
    ["总成本", `¥${ours.cost.toFixed(2)}`, `¥${base.cost.toFixed(2)}`, `-${pct(1 - ours.cost / base.cost, 0)}`],
    ["延迟 P50", `${ours.p50.toFixed(1)} 秒`, `${base.p50.toFixed(1)} 秒`, `-${pct(1 - ours.p50 / base.p50, 0)}`],
    ["延迟 P95", `${ours.p95.toFixed(1)} 秒`, `${base.p95.toFixed(1)} 秒`, `-${pct(1 - ours.p95 / base.p95, 0)}`],
  ];
  const diff = prev ? Math.round(((ours.passed - prev.ours.passed) / n) * 100) : 0;
  const tiles: [string, string, string][] = [
    ["原因准确率", pct(ours.passed / n, 0), prev ? `较上轮 +${diff} 个百分点` : "首轮评测"],
    ["相对基线", `+${Math.round(((ours.passed - base.passed) / n) * 100)}pp`, `McNemar p = ${p.toFixed(3)}`],
    ["总成本", `¥${ours.cost.toFixed(2)}`, `每题 ¥${(ours.cost / n).toFixed(3)}`],
    ["P95 延迟", `${ours.p95.toFixed(1)} 秒`, "目标 60 秒内"],
  ];
  const mine = byCause(run.cases, "ours");
  const theirs = byCause(run.cases, "base");
  const t = TRENDS[trend];

  return (
    <main className="mx-auto max-w-6xl space-y-4 p-3 sm:space-y-5 sm:p-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">归因评测报告</h1>
          <p className="mt-1 text-sm text-zinc-500">5 个数据种子 × 5 类原因，共 {n} 题，每题跑 3 次取多数；另用 {CLEAN_RUNS} 份无异常数据测误报。以下均为演示数据。</p>
        </div>
        <select aria-label="评测轮次" className={select} value={version} onChange={(e) => setVersion(e.target.value)}>
          {[...RUNS].reverse().map((r) => <option key={r.version} value={r.version}>{r.version} · {r.date} · {r.change}</option>)}
        </select>
      </div>

      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map(([k, v, note]) => (
          <div key={k} className="rounded-xl border border-zinc-200 bg-white p-3 sm:p-4">
            <dt className="text-xs text-zinc-500">{k}</dt>
            <dd className="mt-1 text-xl font-semibold tracking-tight tabular-nums sm:text-2xl">{v}</dd>
            <dd className="mt-0.5 text-xs text-zinc-500">{note}</dd>
          </div>
        ))}
      </dl>

      <div className="grid gap-4 sm:gap-5 lg:grid-cols-2">
        <Panel title="与基线对比">
          <p className="text-xs leading-5 text-zinc-500">基线使用同一模型，拿到相同的表结构和指标说明，直接生成查询并判断原因。</p>
          <table aria-label="与基线对比" className="w-full text-[13px] tabular-nums sm:text-sm">
            <thead className="text-xs text-zinc-500">
              <tr className="border-b border-zinc-200"><th className="py-2 text-left font-medium">指标</th><th className="py-2 text-right font-medium text-blue-700">本系统</th><th className="py-2 pl-2 text-right font-medium">基线</th><th className="hidden py-2 text-right font-medium sm:table-cell">差异</th></tr>
            </thead>
            <tbody>
              {rows.map(([k, a, b, d]) => (
                <tr key={k} className="border-b border-zinc-100">
                  <td className="py-2 pr-2 text-zinc-600">{k}</td><td className="py-2 text-right font-medium">{a}</td><td className="py-2 pl-2 text-right text-zinc-500">{b}</td><td className="hidden py-2 text-right text-zinc-600 sm:table-cell">{d}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="space-y-2 pt-1">
            <div className="flex justify-between text-xs"><span className="font-medium">逐题胜负</span><span className="text-zinc-500">精确 McNemar 检验 p = {p.toFixed(3)}</span></div>
            <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full">{tally.map(({ o, k }) => k > 0 && <div key={o} className={OUTCOME_STYLE[o]} style={{ flex: k }} />)}</div>
            <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-600">
              {tally.map(({ o, k }) => <li key={o} className="flex items-center gap-1.5"><i className={`size-2.5 rounded-sm ${OUTCOME_STYLE[o]}`} />{o} {k}</li>)}
            </ul>
          </div>
        </Panel>

        <Panel title="历次趋势" extra={<Segmented label="趋势指标" options={Object.keys(TRENDS) as TrendKey[]} value={trend} onChange={setTrend} />}>
          <div className="flex gap-4 text-xs text-zinc-500">
            <span className="flex items-center gap-1.5"><i className="h-1 w-4 rounded bg-blue-600" />本系统</span>
            <span className="flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-zinc-400" />基线</span>
          </div>
          <Suspense fallback={<div className="h-52" />}>
            <Trend data={RUNS.map((r) => ({ label: r.version, ours: t.get(r, "ours"), base: t.get(r, "base") }))} format={t.format} percent={trend === "准确率"} />
          </Suspense>
          <ul aria-label="历次评测" className="divide-y divide-zinc-100 text-xs">
            {[...RUNS].reverse().slice(0, 3).map((r) => (
              <li key={r.version}>
                <button type="button" onClick={() => setVersion(r.version)} className={`flex w-full gap-3 px-1 py-1.5 text-left hover:bg-zinc-50 ${r.version === version ? "font-medium" : "text-zinc-600"}`}>
                  <span className="font-mono">{r.version}</span><span className="text-zinc-400">{r.date}</span><span className="flex-1 truncate">{r.change}</span><span className="tabular-nums">{t.format(t.get(r, "ours"))}</span>
                </button>
              </li>
            ))}
          </ul>
        </Panel>
      </div>

      <Panel title="按原因的准确率和召回率" extra={<span className="text-xs text-zinc-500">竖线为基线</span>}>
        <p className="text-xs leading-5 text-zinc-500">准确率：判为该原因的题中判对的比例。召回率：该原因的题中被找出的比例。</p>
        <div className="hidden grid-cols-[9rem_5rem_1fr_1fr] gap-6 border-b border-zinc-200 pb-2 text-xs text-zinc-500 sm:grid">
          <span>原因</span><span>题数</span><span>准确率</span><span>召回率</span>
        </div>
        <ul aria-label="按原因统计" className="divide-y divide-zinc-100">
          {mine.map((c, i) => (
            <li key={c.cause} className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-2 py-3 [&>div]:col-span-2 sm:[&>div]:col-span-1 sm:grid-cols-[9rem_5rem_1fr_1fr] sm:gap-6">
              <span className="font-medium">{c.cause}</span>
              <span className="text-right text-xs text-zinc-500 tabular-nums sm:text-left">{c.actual} 题</span>
              <Meter label="准确率" value={c.precision} base={theirs[i].precision} />
              <Meter label="召回率" value={c.recall} base={theirs[i].recall} />
            </li>
          ))}
        </ul>
      </Panel>

      {account.role === "admin" ? <Details run={run} /> : (
        <p className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500"><Lock size={14} aria-hidden />逐题明细仅管理员可见。</p>
      )}
    </main>
  );
}
