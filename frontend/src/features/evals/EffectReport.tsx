import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { fetchEffectCases } from "../../api/client";
import type { EffectCase, EffectRate, EffectRun } from "../../api/generated";
import { pct } from "./format";

const select = "max-w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";
const VERDICTS = { effective: "有效", ineffective: "无效", inconclusive: "无法判断" } as const;
const VERDICT_STYLE = { effective: "bg-emerald-600 text-white", ineffective: "bg-rose-600 text-white", inconclusive: "bg-zinc-500 text-white" };
const KINDS = { false_positive: "误判", miss: "漏判", inconclusive: "无法判断", correct: "判对" } as const;
const FILTERS = ["全部问题", "误判", "漏判", "无法判断", "全部任务"];

const share = (r: EffectRate) => (r.cases ? pct(r.hits / r.cases, 1) : "—");
const frac = (r: EffectRate) => `${r.hits}/${r.cases}`;
const range = (r: EffectRate) => (r.cases ? `${pct(r.low, 1)}–${pct(r.high, 1)}` : "—");
const goal = (v: number) => `${Math.round(v * 100)} 个百分点`;
const pp = (v: number | null) => (v === null ? "—" : `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)}pp`);

function Panel({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="min-w-0 space-y-3 rounded-xl border border-zinc-200 bg-white p-4 text-sm sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="font-semibold">{title}</h2>{extra}</div>
      {children}
    </section>
  );
}

function cellStyle(works: boolean, v: EffectCase["verdict"], n: number) {
  if (!n) return "text-zinc-300";
  if (v === "inconclusive") return "bg-zinc-100 text-zinc-700";
  return (v === "effective") === works ? "bg-blue-50 text-blue-800" : "bg-rose-100 font-semibold text-rose-800";
}

function keep(c: EffectCase, filter: string) {
  if (filter === "全部任务") return true;
  return filter === "全部问题" ? c.kind !== "correct" : KINDS[c.kind] === filter;
}

function Cases({ run, identityId }: { run: EffectRun; identityId: string }) {
  const [filter, setFilter] = useState(FILTERS[0]);
  const client = useQueryClient();
  const query = useQuery({ queryKey: ["evals", identityId, "effects", run.id], queryFn: () => fetchEffectCases(run.id), retry: 1 });
  useEffect(() => {
    if (query.data === null) void client.invalidateQueries({ queryKey: ["me"] });
  }, [client, query.data]);
  const list = (query.data?.cases ?? []).filter((c) => keep(c, filter));
  return (
    <Panel title="任务明细" extra={
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员可见</span>
        <div role="group" aria-label="按问题筛选" className="flex w-fit flex-wrap rounded-md bg-zinc-200/70 p-0.5 text-xs">
          {FILTERS.map((o) => <button key={o} type="button" aria-pressed={o === filter} onClick={() => setFilter(o)} className={`rounded px-2.5 py-1 whitespace-nowrap ${o === filter ? "bg-white font-medium shadow-xs" : "text-zinc-600"}`}>{o}</button>)}
        </div>
      </div>
    }>
      {query.isPending ? <p className="py-6 text-center text-zinc-400">正在读取明细…</p>
        : !query.data ? <p role="alert" className="py-6 text-center text-rose-700">任务明细读取失败。<button type="button" className="underline" onClick={() => void query.refetch()}>重试</button></p>
        : list.length === 0 ? <p className="py-6 text-center text-zinc-400">没有符合条件的任务</p> : (
          <ul aria-label="评测任务列表" className="divide-y divide-zinc-100">
            {list.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
                <span className="w-20 font-mono text-xs text-zinc-500">{c.id}</span>
                <span className="w-48">{c.action} · {c.region} {c.target}</span>
                <span className="flex w-44 items-center gap-1.5 text-zinc-600">{c.truth} → <span className={`rounded px-1.5 py-0.5 text-xs whitespace-nowrap ${VERDICT_STYLE[c.verdict]}`}>{VERDICTS[c.verdict]}</span></span>
                <span className="min-w-0 flex-1 basis-64 text-zinc-600">
                  <span className="mr-2 font-medium text-zinc-800">{KINDS[c.kind]}</span>{c.summary}
                  <span className="block text-xs text-zinc-400 tabular-nums">处理组 {pp(c.treated)} · 对照组 {pp(c.control)} · 净变化 {pp(c.net)}</span>
                </span>
                <span className="text-xs text-zinc-400 tabular-nums">种子 {c.seed}</span>
              </li>
            ))}
          </ul>
        )}
    </Panel>
  );
}

export function EffectReport({ runs, identityId, allowed }: { runs: EffectRun[]; identityId: string; allowed: boolean }) {
  const [chosen, setChosen] = useState("");
  const run = runs.find((r) => r.id === chosen) ?? runs[runs.length - 1];
  const tiles: [string, EffectRate, string, boolean][] = [
    ["误判率", run.falsePositive, "实际无效的任务中，被判为有效的比例", true],
    ["漏判率", run.miss, "实际有效的任务中，被判为无效的比例，延迟生效算实际有效", true],
    ["无法判断比例", run.inconclusive, "全部任务中，因缺少对照或样本不足而未下结论的比例", false],
  ];
  const verdicts = Object.keys(VERDICTS) as EffectCase["verdict"][];
  const fewest = Math.min(...run.actions.map((a) => a.falsePositive.cases));
  const most = Math.max(...run.actions.map((a) => a.falsePositive.cases));
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 flex-1 basis-80">
          <h1 className="text-xl font-semibold">效果验证评测报告</h1>
          <p className="mt-1 text-sm text-zinc-500">{run.seeds} 个新数据种子 × {run.actions.length} 类动作，共 {run.cases} 个任务。直接采用预埋异常的原因和对象，用模拟器里的真实效果核对验证结论，不经过检测和归因。</p>
          <p className="mt-1 text-xs text-zinc-400">{run.time}（北京时间）· 代码 <span className="font-mono">{run.code}</span> · 门槛：销量和访客数净恢复 ≥ {goal(run.countGoal)}，退款率净下降 ≥ {goal(run.refundGoal)}</p>
        </div>
        {runs.length > 1 && (
          <select aria-label="评测轮次" className={select} value={run.id} onChange={(e) => setChosen(e.target.value)}>
            {runs.map((r, i) => <option key={r.id} value={r.id}>第 {i + 1} 轮 · {r.time}</option>).reverse()}
          </select>
        )}
      </div>

      <dl aria-label="效果验证指标" className="grid gap-3 sm:grid-cols-3">
        {tiles.map(([k, r, note, partial]) => (
          <div key={k} data-testid="metric" className="rounded-xl border border-zinc-200 bg-white p-4">
            <dt className="text-sm text-zinc-600">{k}</dt>
            <dd className="mt-1 text-3xl font-semibold tracking-tight tabular-nums">{share(r)}<span className="ml-2 text-sm font-normal text-zinc-500">{frac(r)}</span></dd>
            <dd className="mt-1 text-xs text-zinc-500 tabular-nums">95% 置信区间 {range(r)}</dd>
            <dd className="mt-2 text-xs leading-5 text-zinc-600">{note}{partial && r.undecided > 0 && `。分母含 ${r.undecided} 个无法判断的任务`}</dd>
          </div>
        ))}
      </dl>

      <div className="grid items-start gap-4 sm:gap-5 lg:grid-cols-2">
        <Panel title="真实效果与验证结论" extra={<span className="text-xs text-zinc-500">判对 {share(run.correct)}（{frac(run.correct)}）</span>}>
          <table aria-label="混淆矩阵" className="w-full border-separate border-spacing-1 text-center tabular-nums">
            <thead className="text-xs text-zinc-500">
              <tr><th className="text-left font-medium">真实效果 ＼ 结论</th>{verdicts.map((v) => <th key={v} className="font-medium whitespace-nowrap">{VERDICTS[v]}</th>)}</tr>
            </thead>
            <tbody>
              {run.matrix.map((row) => {
                const n = row.effective + row.ineffective + row.inconclusive;
                return (
                  <tr key={row.truth}>
                    <th className="py-2 text-left font-normal">{row.name}<span className="block text-xs text-zinc-400">{n} 个 · 占 {pct(n / run.cases)}</span></th>
                    {verdicts.map((v) => <td key={v} className={`rounded-md ${cellStyle(row.works, v, row[v])}`}>{row[v]}</td>)}
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="text-xs leading-5 text-zinc-500">延迟生效指干预后 3–5 天才见效，按实际有效计。自然回升指干预无效、但指标自己好转，用来检验对照组能否扣掉这部分变化。</p>
        </Panel>

        <Panel title="分项统计">
          <table aria-label="分项统计" className="w-full text-[13px] tabular-nums sm:text-sm">
            <thead className="text-xs text-zinc-500">
              <tr className="border-b border-zinc-200"><th className="py-2 text-left font-medium">分项</th><th className="py-2 pl-2 text-right font-medium">比例</th><th className="py-2 pl-2 text-right font-medium">95% 区间</th></tr>
            </thead>
            <tbody>
              {run.splits.map(({ key, name, rate: r }) => (
                <tr key={key} className="border-b border-zinc-100 last:border-0">
                  <td className={`py-2 ${name.startsWith("其中") ? "pl-4 text-zinc-500" : ""}`}>{name}{r.undecided > 0 && <span className="block text-xs text-zinc-400">分母含 {r.undecided} 个无法判断</span>}</td>
                  <td className="py-2 pl-2 text-right whitespace-nowrap">{share(r)}<span className="block text-xs text-zinc-400">{frac(r)}</span></td>
                  <td className="py-2 pl-2 text-right text-xs whitespace-nowrap text-zinc-500">{range(r)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      </div>

      <Panel title="按动作统计">
        <div className="overflow-x-auto">
          <table aria-label="按动作统计" className="w-full text-[13px] whitespace-nowrap tabular-nums sm:text-sm">
            <thead className="text-xs text-zinc-500">
              <tr className="border-b border-zinc-200"><th className="py-2 text-left font-medium">动作</th>{["误判率", "漏判率", "无法判断"].map((h) => <th key={h} className="py-2 pl-3 text-right font-medium">{h}</th>)}</tr>
            </thead>
            <tbody>
              {run.actions.map((a) => (
                <tr key={a.key} className="border-b border-zinc-100 last:border-0">
                  <td className="py-3">{a.name}<span className="block text-xs text-zinc-400">{a.note} · {a.cases} 个</span></td>
                  {[a.falsePositive, a.miss, a.inconclusive].map((r, i) => (
                    <td key={i} className="py-3 pl-3 text-right">{share(r)}<span className="ml-1.5 text-xs text-zinc-400">{frac(r)}</span><span className="block text-xs text-zinc-400">{range(r)}</span></td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-xs leading-5 text-zinc-500">每格第二行是 95% 置信区间（Wilson 法）。每类动作里实际无效的任务只有 {fewest === most ? fewest : `${fewest}–${most}`} 个，分类结果仅供参考。</p>
      </Panel>

      {allowed ? <Cases key={run.id} run={run} identityId={identityId} /> : <p className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500"><Lock size={14} aria-hidden />任务明细仅管理员可见。</p>}
    </>
  );
}
