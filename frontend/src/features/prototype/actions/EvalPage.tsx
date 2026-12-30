import { Lock } from "lucide-react";
import { useState } from "react";

import { pct } from "../attribution/calc";
import { wilson } from "../attribution/evals";
import { Panel, Segmented } from "../attribution/ui";
import { CASES, KINDS, score, SEEDS, TRUTHS, VERDICTS, works, type EvalCase } from "./evals";
import { ACTIONS, type Verdict } from "./rules";
import { useStore, VERDICT_STYLE } from "./store";

type Pair = readonly [number, number];
const rate = ([k, n]: Pair) => pct(k / n);
const frac = (p: Pair) => `${rate(p)}（${p[0]}/${p[1]}）`;
const kindOfCase = (c: EvalCase) => (c.verdict === "无法判断" ? "无法判断" : (c.verdict === "有效") === works(c.truth) ? "判对" : c.verdict === "有效" ? "误判" : "漏判");
const FILTERS = ["全部问题", "误判", "漏判", "无法判断"] as const;

function cellStyle(good: boolean, v: Verdict, n: number) {
  if (!n) return "text-zinc-300";
  if (v === "无法判断") return "bg-zinc-100 text-zinc-700";
  return (v === "有效") === good ? "bg-blue-50 text-blue-800" : "bg-rose-100 font-semibold text-rose-800";
}

export function EvalPage() {
  const { account } = useStore();
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("全部问题");
  const s = score(CASES);
  const tiles: [string, Pair, string][] = [
    ["误判率", s.wrong, "实际无效的任务中，被判为有效的比例"],
    ["漏判率", s.missed, "实际有效的任务中，被判为无效的比例"],
    ["无法判断比例", s.unknown, "全部任务中，因缺少对照或样本不足而未下结论的比例"],
  ];
  const share = (t: string) => pct(CASES.filter((c) => c.truth === t).length / CASES.length, 0);
  const list = CASES.filter((c) => kindOfCase(c) !== "判对" && (filter === "全部问题" || kindOfCase(c) === filter));

  return (
    <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-8">
      <div>
        <h1 className="text-xl font-semibold">评测报告 · 效果验证</h1>
        <p className="mt-1 text-sm text-zinc-500">{SEEDS} 个新数据种子 × 3 类动作，共 {s.total} 个任务。用模拟器里的真实效果核对验证结论。以下均为演示数据。</p>
      </div>
      <dl aria-label="效果验证指标" className="grid gap-3 sm:grid-cols-3">
        {tiles.map(([k, p, note]) => (
          <div key={k} data-testid="metric" className="rounded-xl border border-zinc-200 bg-white p-4">
            <dt className="text-sm text-zinc-600">{k}</dt>
            <dd className="mt-1 text-3xl font-semibold tracking-tight tabular-nums">{rate(p)}<span className="ml-2 text-sm font-normal text-zinc-500">{p[0]}/{p[1]}</span></dd>
            <dd className="mt-1 text-xs text-zinc-500 tabular-nums">95% 置信区间 {wilson(p[0], p[1]).map((v) => pct(Math.max(0, v), 0)).join("–")}</dd>
            <dd className="mt-2 text-xs leading-5 text-zinc-600">{note}</dd>
          </div>
        ))}
      </dl>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Panel title="真实效果与验证结论" extra={<span className="text-xs text-zinc-500">判对 {frac(s.right)}</span>}>
          <table aria-label="真实效果与验证结论" className="w-full border-separate border-spacing-1 text-center tabular-nums">
            <thead className="text-xs text-zinc-500">
              <tr><th className="text-left font-medium">真实效果 ＼ 结论</th>{VERDICTS.map((v) => <th key={v} className="font-medium whitespace-nowrap">{v}</th>)}</tr>
            </thead>
            <tbody>
              {TRUTHS.map((t) => (
                <tr key={t}>
                  <th className="py-2 text-left font-normal">{t}<span className="block text-xs text-zinc-400">占 {share(t)}</span></th>
                  {VERDICTS.map((v) => {
                    const n = CASES.filter((c) => c.truth === t && c.verdict === v).length;
                    return <td key={v} className={`rounded-md ${cellStyle(works(t), v, n)}`}>{n}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-xs leading-5 text-zinc-500">延迟生效指干预后 3–5 天才见效，按实际有效计。自然回升指干预无效、但指标自己好转，用来检验对照组能否扣掉这部分变化。</p>
        </Panel>
        <Panel title="按动作统计">
          <div className="overflow-x-auto">
            <table aria-label="按动作统计" className="w-full text-[13px] whitespace-nowrap tabular-nums sm:text-sm">
              <thead className="text-xs text-zinc-500">
                <tr className="border-b border-zinc-200"><th className="py-2 text-left font-medium">动作</th>{["误判率", "漏判率", "无法判断"].map((h) => <th key={h} className="py-2 pl-3 text-right font-medium">{h}</th>)}</tr>
              </thead>
              <tbody>
                {KINDS.map((k) => {
                  const x = score(CASES.filter((c) => c.kind === k));
                  return (
                    <tr key={k} className="border-b border-zinc-100 last:border-0">
                      <td className="py-3">{ACTIONS[k].name}<span className="block text-xs text-zinc-400">{ACTIONS[k].metric} · {ACTIONS[k].days} 天</span></td>
                      {[x.wrong, x.missed, x.unknown].map((p, i) => <td key={i} className="py-3 pl-3 text-right">{rate(p)}<span className="block text-xs text-zinc-400">{p[0]}/{p[1]}</span></td>)}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="text-xs leading-5 text-zinc-500">每类动作里实际无效的任务只有 4 个，单个任务就会让误判率变化 25 个百分点，分类结果仅供参考。</p>
        </Panel>
      </div>
      {account.role === "admin" ? (
        <Panel title="问题任务明细" extra={<div className="flex flex-wrap items-center gap-2"><span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员可见</span><Segmented label="按问题筛选" options={FILTERS} value={filter} onChange={setFilter} /></div>}>
          <ul aria-label="问题任务列表" className="divide-y divide-zinc-100">
            {list.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
                <span className="w-12 font-mono text-xs text-zinc-500">{c.id}</span>
                <span className="w-32">{ACTIONS[c.kind].name} · {c.region}</span>
                <span className="flex w-52 items-center gap-1.5 text-zinc-600">{c.truth} → <span className={`rounded px-1.5 py-0.5 text-xs ${VERDICT_STYLE[c.verdict]}`}>{c.verdict}</span></span>
                <span className="min-w-0 flex-1 basis-56 text-zinc-600"><span className="mr-2 font-medium text-zinc-800">{kindOfCase(c)}</span>{c.note}</span>
                <span className="text-xs text-zinc-400 tabular-nums">种子 {c.seed}</span>
              </li>
            ))}
          </ul>
        </Panel>
      ) : <p className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500"><Lock size={14} aria-hidden />问题任务明细仅管理员可见。</p>}
    </main>
  );
}
