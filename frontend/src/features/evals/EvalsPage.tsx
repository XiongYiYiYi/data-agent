import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Lock, X } from "lucide-react";
import { lazy, Suspense, useEffect, useState, type ReactNode } from "react";

import { fetchEvalCases, fetchEvals } from "../../api/client";
import type { EvalAnswer, EvalRate, EvalRun } from "../../api/generated";
import { EffectReport } from "./EffectReport";
import { CLEAN, count, filterCases, intro, KINDS, method, MINE, OUTCOME_STYLE, OUTCOMES, pct, points, pValue, rate, rows, secs, TRENDS, value, yuan, type Kind, type Outcome, type TrendKey } from "./format";

const Trend = lazy(() => import("./Trend"));
const EFFECTS = "效果验证";
const select = "max-w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";

function Panel({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="min-w-0 space-y-3 rounded-xl border border-zinc-200 bg-white p-4 text-sm sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">{title}</h2>
        {extra}
      </div>
      {children}
    </section>
  );
}

function Segmented<T extends string>({ label, options, value: current, onChange }: { label: string; options: readonly T[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex w-fit max-w-full flex-wrap rounded-md bg-zinc-200/70 p-0.5 text-xs">
      {options.map((o) => (
        <button key={o} type="button" aria-pressed={o === current} onClick={() => onChange(o)} className={`rounded px-2.5 py-1 whitespace-nowrap ${o === current ? "bg-white font-medium shadow-xs" : "text-zinc-600"}`}>{o}</button>
      ))}
    </div>
  );
}

function Failed({ text, retry }: { text: string; retry: () => void }) {
  return <p role="alert" className="py-10 text-center text-sm text-rose-700">{text}<button type="button" className="underline" onClick={retry}>重试</button></p>;
}

function useRelogin(data: unknown) {
  const client = useQueryClient();
  useEffect(() => {
    // 登录失效时重新读取身份，由外层跳到登录页。
    if (data === null) void client.invalidateQueries({ queryKey: ["me"] });
  }, [client, data]);
}

function Meter({ label, mine, base }: { label: string; mine: EvalRate | null; base: EvalRate | null }) {
  const v = rate(mine);
  const b = rate(base);
  return (
    <div className="min-w-0 space-y-1">
      <div className="flex items-baseline justify-between gap-1 text-xs">
        <span>
          <span className="mr-2 text-zinc-500 sm:hidden">{label}</span>
          <span className="text-sm font-medium tabular-nums">{v === null ? "—" : pct(v)}</span>
          {mine && v !== null && <span className="ml-1.5 text-zinc-400 tabular-nums">{count(mine)}</span>}
        </span>
        {base && <span className="text-zinc-500 tabular-nums">基线 {b === null ? "—" : pct(b)}</span>}
      </div>
      <div className="relative h-2 rounded-full bg-zinc-100">
        <div className="h-full rounded-full bg-blue-600" style={{ width: `${(v ?? 0) * 100}%` }} />
        {b !== null && <div className="absolute -top-0.5 h-3 w-0.5 -translate-x-1/2 bg-zinc-700" style={{ left: `${b * 100}%` }} />}
      </div>
    </div>
  );
}

function Verdict({ who, a }: { who: string; a: EvalAnswer }) {
  return (
    <span>
      <span className="text-xs text-zinc-400 lg:hidden">{who} </span>
      <span className={`inline-flex items-center gap-1 ${a.passed ? "text-zinc-700" : "font-medium text-rose-700"}`}>
        {a.passed ? <Check size={13} className="shrink-0 text-blue-600" aria-label="正确" /> : <X size={13} className="shrink-0" aria-label="错误" />}{a.label}
      </span>
      {a.votes > 0 && <span className="ml-1 text-xs text-zinc-400" title="与最终判定一致的次数 / 执行次数">{a.votes}/{a.attempts}</span>}
    </span>
  );
}

function Details({ run, identityId }: { run: EvalRun; identityId: string }) {
  const [result, setResult] = useState("");
  const [group, setGroup] = useState("");
  const query = useQuery({ queryKey: ["evals", identityId, run.id], queryFn: () => fetchEvalCases(run.id), retry: 1 });
  useRelogin(query.data);
  const attr = run.kind === "attribution";
  const paired = run.baseline !== null;
  const list = filterCases(query.data?.cases ?? [], result, result === CLEAN ? "" : group);
  const cols = attr ? "lg:grid-cols-[4.5rem_minmax(0,1fr)_7rem_10rem_10rem_3.5rem]" : paired ? "lg:grid-cols-[7rem_minmax(0,1fr)_7rem_10rem_10rem]" : "lg:grid-cols-[7rem_minmax(0,1fr)_7rem_12rem]";
  const heads = ["编号", "题目", attr ? "真实原因" : "类别", "本系统", ...(paired ? ["基线"] : []), ...(attr ? ["种子"] : [])];
  return (
    <Panel title="逐题明细" extra={
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员可见</span>
        <select aria-label="按结果筛选" className={select} value={result} onChange={(e) => setResult(e.target.value)}>
          <option value="">全部结果</option>{[MINE, ...(paired ? Object.values(OUTCOMES) : []), ...(run.clean ? [CLEAN] : [])].map((o) => <option key={o}>{o}</option>)}
        </select>
        {result !== CLEAN && (
          <select aria-label={attr ? "按真实原因筛选" : "按类别筛选"} className={select} value={group} onChange={(e) => setGroup(e.target.value)}>
            <option value="">{attr ? "全部原因" : "全部类别"}</option>{run.groups.map((g) => <option key={g.key}>{g.name}</option>)}
          </select>
        )}
      </div>
    }>
      {query.isPending && <p className="py-6 text-center text-zinc-400">正在读取明细…</p>}
      {query.isError && <Failed text="逐题明细读取失败。" retry={() => void query.refetch()} />}
      {query.data && (
        <div>
          <div className={`hidden ${cols} gap-3 border-b border-zinc-200 pb-2 text-xs text-zinc-500 lg:grid`}>{heads.map((h) => <span key={h}>{h}</span>)}</div>
          {list.length === 0 && <p className="py-6 text-center text-zinc-400">没有符合条件的题目</p>}
          <ul aria-label="逐题明细列表" className="divide-y divide-zinc-100">
            {list.map((c) => (
              <li key={c.id} className={`grid grid-cols-2 gap-x-3 gap-y-1 py-2.5 ${cols}`}>
                <span className="font-mono text-xs leading-5 break-all text-zinc-500">{c.id}</span>
                <span className="order-first col-span-2 wrap-anywhere lg:order-none lg:col-span-1">
                  {c.question}<span className="ml-2 text-xs whitespace-nowrap text-zinc-400">{c.user}账号</span>
                  {c.system.note && <span className="block text-xs whitespace-pre-line text-rose-700">本系统：{c.system.note}</span>}
                  {c.baseline?.note && <span className="block text-xs whitespace-pre-line text-zinc-500">基线：{c.baseline.note}</span>}
                </span>
                <span><span className="text-xs text-zinc-400 lg:hidden">{attr ? "真实" : "类别"} </span>{c.group}{c.separate && <span className="block text-xs text-zinc-400">不计入主对比</span>}</span>
                <Verdict who="本系统" a={c.system} />
                {c.baseline && <Verdict who="基线" a={c.baseline} />}
                {attr && <span className="hidden text-zinc-500 tabular-nums lg:block">{c.seed}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

function Report({ runs, identityId, allowed }: { runs: EvalRun[]; identityId: string; allowed: boolean }) {
  const [chosen, setChosen] = useState("");
  const [trend, setTrend] = useState<TrendKey>("准确率");
  const found = runs.findIndex((r) => r.id === chosen);
  const index = found < 0 ? runs.length - 1 : found;
  const run = runs[index];
  const prev = runs[index - 1];
  const { system: ours, baseline: base, paired } = run;
  const attr = run.kind === "attribution";
  const kind = KINDS[run.kind];
  const label = (i: number) => `第 ${i + 1} 轮`;
  const t = TRENDS[trend];
  const tiles: [string, string, string][] = [
    [kind.score, pct(value(ours.score), 1), prev ? `较上轮 ${points(ours.score, prev.system.score)}${prev.suite !== run.suite ? "（题集有变）" : ""}` : "首轮评测"],
    base && paired ? ["相对基线", points(ours.score, base.score, "pp"), `McNemar ${pValue(paired.p)}`] : ["越权 / 数字错误", `${ours.leaks ?? 0} / ${ours.numberErrors ?? 0}`, "出现一次即判该题失败"],
    [attr ? "正式题目成本" : "总成本", yuan(ours.cost), `每次执行 ${yuan(ours.cost / Math.max(ours.attempts, 1))}`],
    ["P95 延迟", secs(ours.p95), run.limit ? `单次上限 ${run.limit} 秒` : `P50 ${secs(ours.p50)}`],
  ];
  const grid = attr ? "sm:grid-cols-[9rem_5rem_1fr_1fr]" : "sm:grid-cols-[12rem_5rem_1fr]";

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 flex-1 basis-80">
          <h1 className="text-xl font-semibold">{kind.title}</h1>
          <p className="mt-1 text-sm text-zinc-500">{intro(run)}</p>
          <p className="mt-1 text-xs text-zinc-400">{run.time}（北京时间）· 模型 {run.model} · 提示词 {run.prompt} · 代码 <span className="font-mono">{run.code}</span></p>
        </div>
        <select aria-label="评测轮次" className={select} value={run.id} onChange={(e) => setChosen(e.target.value)}>
          {runs.map((r, i) => <option key={r.id} value={r.id}>{label(i)} · {r.time} · {r.prompt}</option>).reverse()}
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
        <Panel title={base ? "与基线对比" : "总体结果"}>
          {base && <p className="text-xs leading-5 text-zinc-500">{method(run)}</p>}
          <table aria-label={base ? "与基线对比" : "总体结果"} className="w-full text-[13px] tabular-nums sm:text-sm">
            <thead className="text-xs text-zinc-500">
              <tr className="border-b border-zinc-200">
                <th className="py-2 text-left font-medium">指标</th><th className="py-2 text-right font-medium text-blue-700">本系统</th>
                {base && <><th className="py-2 pl-2 text-right font-medium">基线</th><th className="hidden py-2 text-right font-medium sm:table-cell">差异</th></>}
              </tr>
            </thead>
            <tbody>
              {rows(run).map(([k, a, b, d]) => (
                <tr key={k} className="border-b border-zinc-100">
                  <td className="py-2 pr-2 text-zinc-600">{k}</td><td className="py-2 text-right font-medium">{a}</td>
                  {base && <><td className="py-2 pl-2 text-right text-zinc-500">{b}</td><td className="hidden py-2 pl-2 text-right text-zinc-600 sm:table-cell">{d}</td></>}
                </tr>
              ))}
            </tbody>
          </table>
          {paired && (
            <div className="space-y-2 pt-1">
              <div className="flex flex-wrap justify-between gap-1 text-xs"><span className="font-medium">逐题胜负</span><span className="text-zinc-500">精确 McNemar 检验 {pValue(paired.p)}</span></div>
              <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full">{(Object.keys(OUTCOMES) as Outcome[]).map((o) => paired[o] > 0 && <div key={o} className={OUTCOME_STYLE[o]} style={{ flex: paired[o] }} />)}</div>
              <ul aria-label="逐题胜负" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-600">
                {(Object.keys(OUTCOMES) as Outcome[]).map((o) => <li key={o} className="flex items-center gap-1.5"><i className={`size-2.5 rounded-sm ${OUTCOME_STYLE[o]}`} />{OUTCOMES[o]} {paired[o]}</li>)}
              </ul>
            </div>
          )}
          {run.clean && <p className="text-xs leading-5 text-zinc-500">检测阶段在 {run.clean.windows} 个无异常窗口中报出 {run.clean.events.passed} 个事件（按区域窗口计 {count(run.clean.events)}）。{run.clean.probes} 个归因探测中 {run.clean.moved} 个需要取证。</p>}
        </Panel>

        <Panel title="历次趋势" extra={<Segmented label="趋势指标" options={Object.keys(TRENDS) as TrendKey[]} value={trend} onChange={setTrend} />}>
          <div className="flex gap-4 text-xs text-zinc-500">
            <span className="flex items-center gap-1.5"><i className="h-1 w-4 rounded bg-blue-600" />本系统</span>
            {base && <span className="flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-zinc-400" />基线</span>}
          </div>
          <Suspense fallback={<div className="h-52" />}>
            <Trend data={runs.map((r, i) => ({ label: label(i), time: r.time, ours: t.get(r.system), base: r.baseline ? t.get(r.baseline) : null }))} format={t.format} percent={trend === "准确率"} />
          </Suspense>
          {runs.length === 1 && <p className="text-xs text-zinc-500">目前只有 1 轮真实运行，后续轮次会接在这里。</p>}
          <ul aria-label="历次评测" className="divide-y divide-zinc-100 text-xs">
            {runs.map((r, i) => (
              <li key={r.id}>
                <button type="button" aria-pressed={r.id === run.id} onClick={() => setChosen(r.id)} className={`flex w-full gap-3 px-1 py-1.5 text-left hover:bg-zinc-50 ${r.id === run.id ? "font-medium" : "text-zinc-600"}`}>
                  <span>{label(i)}</span><span className="text-zinc-400">{r.time}</span><span className="flex-1 truncate">{r.prompt}</span><span className="tabular-nums">{t.format(t.get(r.system))}</span>
                </button>
              </li>
            )).reverse()}
          </ul>
        </Panel>
      </div>

      <Panel title={attr ? "按原因的准确率和召回率" : "分类通过率"} extra={base && <span className="text-xs text-zinc-500">竖线为基线</span>}>
        {attr && <p className="text-xs leading-5 text-zinc-500">准确率：判为该原因的题中判对的比例。召回率：该原因的题中被找出的比例。</p>}
        <div className={`hidden ${grid} gap-6 border-b border-zinc-200 pb-2 text-xs text-zinc-500 sm:grid`}>
          <span>{attr ? "原因" : "类别"}</span><span>题数</span>{attr ? <><span>准确率</span><span>召回率</span></> : <span>通过率</span>}
        </div>
        <ul aria-label={attr ? "按原因统计" : "分类统计"} className="divide-y divide-zinc-100">
          {run.groups.map((g) => (
            <li key={g.key} className={`grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-2 py-3 [&>div]:col-span-2 sm:[&>div]:col-span-1 ${grid} sm:gap-6`}>
              <span className="font-medium">{g.name}{g.separate && <span className="ml-1 text-xs font-normal text-zinc-400">不计入主对比</span>}</span>
              <span className="text-right text-xs text-zinc-500 tabular-nums sm:text-left">{g.cases} 题</span>
              {attr && <Meter label="准确率" mine={g.precision} base={g.baselinePrecision} />}
              <Meter label={attr ? "召回率" : "通过率"} mine={g.system} base={g.baseline} />
            </li>
          ))}
        </ul>
      </Panel>

      {allowed ? <Details key={run.id} run={run} identityId={identityId} /> : (
        <p className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500"><Lock size={14} aria-hidden />逐题明细仅管理员可见。</p>
      )}
    </>
  );
}

export default function EvalsPage({ identityId }: { identityId: string }) {
  const query = useQuery({ queryKey: ["evals", identityId], queryFn: fetchEvals, retry: 1 });
  const data = query.data;
  useRelogin(data);
  const [picked, setPicked] = useState<string | null>(null);
  const kinds = (Object.keys(KINDS) as Kind[]).filter((k) => data?.runs.some((r) => r.kind === k));
  const effects = data?.effects ?? [];
  const tabs = [...kinds.map((k) => KINDS[k].tab), ...(effects.length ? [EFFECTS] : [])];
  const tab = picked && tabs.includes(picked) ? picked : tabs[0];
  const kind = kinds.find((k) => KINDS[k].tab === tab);

  return (
    <main className="mx-auto max-w-6xl space-y-4 p-3 sm:space-y-5 sm:p-8">
      {query.isPending && <p className="py-10 text-center text-sm text-zinc-400">正在读取评测结果…</p>}
      {(query.isError || data === null) && !data && <Failed text="评测结果读取失败。" retry={() => void query.refetch()} />}
      {data && data.skipped > 0 && <p role="status" className="text-xs text-amber-700">有 {data.skipped} 份评测结果无法读取或不完整，已略过。</p>}
      {data && !tab && (
        <>
          <h1 className="text-xl font-semibold">评测报告</h1>
          <p className="py-10 text-center text-sm text-zinc-500">还没有评测结果。</p>
        </>
      )}
      {data && tab && (
        <>
          <Segmented label="评测类型" options={tabs} value={tab} onChange={setPicked} />
          {kind ? <Report key={kind} runs={data.runs.filter((r) => r.kind === kind)} identityId={identityId} allowed={data.canViewCases} />
            : <EffectReport runs={effects} identityId={identityId} allowed={data.canViewCases} />}
        </>
      )}
    </main>
  );
}
