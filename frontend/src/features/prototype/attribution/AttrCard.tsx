import { Ban, Check, CircleHelp, DatabaseZap, FileSearch, RotateCcw, ShieldAlert, TriangleAlert, X } from "lucide-react";
import { useState, type ReactNode } from "react";

import { metricOf } from "../catalog";
import { change, DATA_END, delta, isRatio, MAX_STEPS, MIN_SAMPLES, rangeText, show, span, tone, type AttrMetric } from "./calc";
import type { Analysis, Breakdown } from "./data";
import type { Turn } from "./session";
import { CauseBadge, Fold, Notice, Segmented } from "./ui";
import { Waterfall } from "./Waterfall";

const card = "space-y-5 rounded-xl border border-zinc-200 bg-white p-4 shadow-xs sm:p-5";

export function Basis({ a }: { a: Analysis }) {
  const m = metricOf(a.query.metric);
  const { baseline: b, query: q } = a;
  const rows: [string, ReactNode][] = [
    ["指标口径", <><span className="font-medium text-zinc-900">{m.name}</span>（{m.formula}）：{m.definition}</>],
    ["本期", `${rangeText(q.start, q.end)}（${span(q.start, q.end)} 天）`],
    ["对比基期", (
      <>
        <span className="font-medium text-zinc-900">{rangeText(b.from, b.to)}</span>
        ，本期之前 4 周，按星期几对齐{isRatio(q.metric) ? "，用合计值相除" : "求日均后合计"}
        {b.excluded.length > 0 && `，已剔除已知异常日 ${b.excluded.map((d) => d.slice(5)).join("、")}`}。
        <span className="text-zinc-500">与问数的环比口径不同。</span>
      </>
    )],
    ["筛选范围", `${a.filters}（数据权限：${a.permission}）`],
  ];
  return (
    <dl aria-label="口径说明" className="grid grid-cols-[3.5rem_1fr] gap-x-3 gap-y-1 rounded-lg bg-zinc-50 px-3 py-2.5 text-xs leading-5">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-zinc-500">{k}</dt>
          <dd className="min-w-0 text-zinc-700">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Block({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-medium">{title}</h3>
        {extra}
      </div>
      {children}
    </section>
  );
}

function Factors({ result, metric }: { result: Breakdown; metric: AttrMetric }) {
  const [view, setView] = useState<"图表" | "表格">("图表");
  const ratio = isRatio(metric);
  return (
    <Block title={ratio ? "结构与比率拆解" : "因子拆解"} extra={<Segmented label="拆解视图" options={["图表", "表格"] as const} value={view} onChange={setView} />}>
      {view === "图表" ? <Waterfall result={result} metric={metric} /> : (
        <table aria-label="因子拆解明细" className="w-full text-sm tabular-nums">
          <thead className="text-xs text-zinc-500">
            <tr className="border-b border-zinc-200">
              <th className="py-2 text-left font-medium">因子</th>
              {!ratio && <><th className="py-2 text-right font-medium">基期</th><th className="py-2 text-right font-medium">本期</th></>}
              <th className="py-2 text-right font-medium">贡献</th>
            </tr>
          </thead>
          <tbody>
            {result.factors.map((f) => (
              <tr key={f.name} className="border-b border-zinc-100">
                <td className="py-2">{f.name}</td>
                {!ratio && <><td className="py-2 text-right text-zinc-500">{f.before}</td><td className="py-2 text-right">{f.after}</td></>}
                <td className={`py-2 text-right ${tone(f.value, metric)}`}>{delta(f.value, metric)}</td>
              </tr>
            ))}
            <tr className="font-medium">
              <td className="py-2">合计</td>
              {!ratio && <><td className="py-2 text-right text-zinc-500">{show(result.before, metric)}</td><td className="py-2 text-right">{show(result.after, metric)}</td></>}
              <td className={`py-2 text-right ${tone(result.after - result.before, metric)}`}>{delta(result.after - result.before, metric)}</td>
            </tr>
          </tbody>
        </table>
      )}
    </Block>
  );
}

function Dimensions({ result, metric }: { result: Breakdown; metric: AttrMetric }) {
  const [picked, setPicked] = useState(result.dims[0]?.name ?? "");
  const [all, setAll] = useState(false);
  const dim = result.dims.find((d) => d.name === picked) ?? result.dims[0];
  if (!dim) return null;
  const max = Math.max(...dim.rows.map((r) => Math.abs(r.value))) || 1;
  const rows = all ? dim.rows : dim.rows.slice(0, 4);
  const total = result.after - result.before;
  return (
    <Block title="维度贡献" extra={result.dims.length > 1 ? <Segmented label="拆分维度" options={result.dims.map((d) => d.name)} value={dim.name} onChange={(v) => { setPicked(v); setAll(false); }} /> : <span className="text-xs text-zinc-500">按{dim.name}</span>}>
      <ul aria-label={`按${dim.name}的贡献`} className="space-y-2.5">
        {rows.map((r) => (
          <li key={r.name} className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 text-sm tabular-nums sm:grid-cols-[5.5rem_1fr_7.5rem]">
            <span className="truncate">{r.name}</span>
            <span className={`text-right font-medium whitespace-nowrap sm:order-2 ${tone(r.value, metric)}`}>{delta(r.value, metric)}</span>
            <div className="col-span-2 h-1.5 rounded-full bg-zinc-100 sm:order-1 sm:col-span-1">
              <div className={`h-full rounded-full ${r.value > 0 ? "bg-red-400" : "bg-emerald-400"}`} style={{ width: `${(Math.abs(r.value) / max) * 100}%` }} />
            </div>
            <div className="col-span-2 flex flex-wrap justify-between gap-x-3 text-xs text-zinc-500 sm:order-3 sm:col-start-2">
              <span>{show(r.before, metric)} → {show(r.after, metric)}</span>
              {r.mix !== undefined && r.rate !== undefined
                ? <span>结构 {delta(r.mix, metric, true)} · 比率 {delta(r.rate, metric, true)}</span>
                : Math.abs(total) >= 1 && <span>占总变化 {Math.round((r.value / total) * 100)}%</span>}
            </div>
          </li>
        ))}
      </ul>
      {dim.rows.length > 4 && (
        <button type="button" onClick={() => setAll(!all)} className="text-xs text-blue-700 hover:underline">{all ? "收起" : `展开其余 ${dim.rows.length - 4} 项`}</button>
      )}
    </Block>
  );
}

export function Decomposition({ a }: { a: Analysis }) {
  if (!a.result) return null;
  const { before, after } = a.result;
  const m = a.query.metric;
  return (
    <>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums">
        <span className="text-2xl font-semibold tracking-tight">{show(after, m)}</span>
        <span className={`text-sm font-medium ${tone(after - before, m)}`}>{change(after, before, m)}</span>
        <span className="text-xs text-zinc-500">基期 {show(before, m)}</span>
      </div>
      <Factors result={a.result} metric={m} />
      <Dimensions result={a.result} metric={m} />
    </>
  );
}

export function Conclusion({ a }: { a: Analysis }) {
  if (!a.cause) return null;
  const unknown = a.status === "unknown";
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 text-sm">
        <span className="text-zinc-500">主因</span>
        <CauseBadge cause={a.cause} />
      </div>
      <p data-testid="conclusion" className="text-[15px] leading-7 text-zinc-800">{a.conclusion}</p>
      {unknown && (
        <p className="flex gap-2 rounded-lg bg-zinc-100 px-3 py-2 text-xs leading-5 text-zinc-700">
          <CircleHelp size={14} className="mt-0.5 shrink-0" aria-hidden />
          没有足够证据时不猜测原因。拆解结果仍然有效，可结合线下信息继续排查。
        </p>
      )}
    </div>
  );
}

export function EvidenceList({ a, onOpen }: { a: Analysis; onOpen?: (id: string) => void }) {
  if (!a.evidence.length) return null;
  return (
    <Block title="证据" extra={<span className="text-xs text-zinc-500">取证 {a.evidence.length} / {MAX_STEPS} 步</span>}>
      <ul className="divide-y divide-zinc-100 rounded-lg border border-zinc-200">
        {a.evidence.map((e) => (
          <li key={e.id} className="space-y-1 px-3 py-2.5 text-sm">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
              <span className="font-mono text-zinc-400">{e.id}</span>
              <span className="rounded bg-zinc-100 px-1.5 py-0.5 text-zinc-700">{e.tool}</span>
              <span className="text-zinc-500">{e.target}</span>
              <span className={`ml-auto ${e.supports ? "font-medium text-blue-700" : "text-zinc-400"}`}>{e.supports ? "支持主因" : "未见异常"}</span>
            </div>
            <p className="leading-6 text-zinc-700">
              {e.text}
              {onOpen && <button type="button" aria-label={`查看证据 ${e.id}`} onClick={() => onOpen(e.id)} className="ml-2 text-xs whitespace-nowrap text-blue-700 hover:underline">明细</button>}
            </p>
          </li>
        ))}
      </ul>
    </Block>
  );
}

const VERDICT = { 成立: "bg-blue-50 text-blue-700", 排除: "bg-zinc-100 text-zinc-600", 未取证: "border border-dashed border-zinc-300 text-zinc-400" };

export function Process({ a }: { a: Analysis }) {
  const spent = (a.steps.reduce((s, x) => s + x.ms, 0) / 1000).toFixed(1);
  return (
    <div className="space-y-1.5">
      {a.hypotheses.length > 0 && (
        <Fold title={`假设清单 · ${a.hypotheses.length} 条`}>
          <ul aria-label="假设清单" className="space-y-2 pl-4">
            {a.hypotheses.map((h) => (
              <li key={h.cause} className="flex flex-wrap items-center gap-2 leading-5">
                <span className={`w-12 shrink-0 rounded text-center ${VERDICT[h.status]}`}>{h.status}</span>
                <span className="font-medium text-zinc-800">{h.cause}</span>
                <span className="text-zinc-600">{h.guess}</span>
                {h.refs.length > 0 && <span className="font-mono text-zinc-400">{h.refs.join("、")}</span>}
              </li>
            ))}
          </ul>
        </Fold>
      )}
      <Fold title={`分析过程 · ${a.steps.length} 步 · ${spent} 秒`}>
        <ol aria-label="分析过程" className="ml-1.5 space-y-1.5 border-l border-zinc-200 pl-4">
          {a.steps.map((s, i) => (
            <li key={i} className="flex items-baseline gap-2">
              {s.ok ? <Check size={12} className="shrink-0 self-center text-blue-600" aria-hidden /> : <X size={12} className="shrink-0 self-center text-rose-500" aria-label="未通过" />}
              <span className="min-w-0 flex-1 text-zinc-700">{s.name}{s.note && <span className="ml-2 text-zinc-400">{s.note}</span>}</span>
              <span className="shrink-0 tabular-nums">{(s.ms / 1000).toFixed(1)} 秒</span>
            </li>
          ))}
        </ol>
      </Fold>
    </div>
  );
}

export function Samples({ a }: { a: Analysis }) {
  return (
    <ul aria-label="基期有效天数" className="grid grid-cols-4 gap-1.5 sm:grid-cols-7">
      {a.baseline.samples.map((s) => (
        <li key={s.day} className={`rounded-md px-1 py-1.5 text-center text-xs ${s.count < MIN_SAMPLES ? "bg-amber-50 text-amber-800 ring-1 ring-amber-200" : "bg-zinc-50 text-zinc-600"}`}>
          <div>{s.day}</div>
          <div className="font-medium tabular-nums">{s.count} 天</div>
        </li>
      ))}
    </ul>
  );
}

const LIVE = ["计算基期", "拆解变化", "列出假设并取证", "复核推理"];

interface Props { turn: Turn; onEvidence: (id?: string) => void; onRetry?: () => void }

export function AttrCard({ turn, onEvidence, onRetry }: Props) {
  return (
    <article data-testid="turn" data-kind={turn.kind === "done" ? turn.a.status : turn.kind} className="space-y-3">
      <div className="flex justify-end">
        <p className="max-w-[85%] rounded-2xl rounded-br-sm bg-zinc-900 px-4 py-2 text-[15px] leading-6 break-words text-white">{turn.question}</p>
      </div>
      <Body turn={turn} onEvidence={onEvidence} onRetry={onRetry} />
    </article>
  );
}

function Body({ turn, onEvidence, onRetry }: Props) {
  if ("text" in turn) {
    const denied = turn.kind === "forbidden";
    return <Notice icon={denied ? ShieldAlert : Ban} title={denied ? "无权查看" : "暂时无法归因"} tone={denied ? "border-violet-200 bg-violet-50 text-violet-950" : "border-zinc-200 bg-zinc-100/70 text-zinc-800"}><p>{turn.text}</p></Notice>;
  }
  const { a } = turn;
  if (turn.kind === "running") {
    const live = a.status === "insufficient" ? LIVE.slice(0, 1) : LIVE;
    return (
      <div className={card}>
        <Basis a={a} />
        <ol aria-live="polite" className="space-y-2 text-sm">
          {live.slice(0, turn.done + 1).map((s, i) => (
            <li key={s} className={`flex items-center gap-2 ${i < turn.done ? "text-zinc-500" : ""}`}>
              {i < turn.done ? <Check size={14} className="text-blue-600" aria-hidden /> : <span className="size-3.5 animate-spin rounded-full border-2 border-blue-600 border-t-transparent" />}
              {s}
            </li>
          ))}
        </ol>
      </div>
    );
  }
  return (
    <div className={card}>
      <Basis a={a} />
      {a.status === "insufficient" && (
        <>
          <Notice icon={DatabaseZap} title="数据不足" tone="border-zinc-200 bg-zinc-50 text-zinc-800"><p>{a.problem}</p></Notice>
          <Block title="基期各星期的有效天数" extra={<span className="text-xs text-zinc-500">每个星期几至少 {MIN_SAMPLES} 天</span>}><Samples a={a} /></Block>
        </>
      )}
      {a.status === "review_failed" && (
        <Notice icon={TriangleAlert} title="复核未通过" tone="border-amber-200 bg-amber-50 text-amber-900">
          <p>{a.problem}</p>
          {onRetry && <button type="button" onClick={onRetry} className="flex items-center gap-1.5 rounded-md border border-current/30 bg-white px-3 py-1 text-sm"><RotateCcw size={14} aria-hidden />重新分析</button>}
        </Notice>
      )}
      <Conclusion a={a} />
      <Decomposition a={a} />
      <EvidenceList a={a} onOpen={onEvidence} />
      <div className="space-y-3 border-t border-zinc-100 pt-3">
        <Process a={a} />
        <div className="flex items-center justify-between text-xs text-zinc-400">
          <span>数据截至 {DATA_END}</span>
          <button type="button" onClick={() => onEvidence()} className="flex items-center gap-1.5 rounded-md px-2 py-1.5 text-zinc-600 hover:bg-zinc-100"><FileSearch size={14} aria-hidden />查看依据</button>
        </div>
      </div>
    </div>
  );
}
