import { Check, ChevronRight, CircleHelp, DatabaseZap, TriangleAlert, X, type LucideIcon } from "lucide-react";
import { lazy, Suspense, useState, type ReactNode } from "react";

import { change, delta, isRatio, show, span, spent, tone, type Attribution, type Breakdown } from "./attribution";
import { periodText, type Basis } from "./model";

const Waterfall = lazy(() => import("./Waterfall"));

export function CauseBadge({ cause, name }: { cause: string | null; name: string }) {
  const style = !cause ? "bg-amber-50 text-amber-800 ring-amber-200" : cause === "unknown" ? "bg-zinc-100 text-zinc-700 ring-zinc-300" : "bg-blue-50 text-blue-800 ring-blue-200";
  return <span data-testid="cause" className={`inline-block rounded-md px-2 py-0.5 text-sm font-medium whitespace-nowrap ring-1 ring-inset ${style}`}>{name}</span>;
}

export function AttrNotice({ icon: Icon, title, tone: style, children }: { icon: LucideIcon; title: string; tone: string; children: ReactNode }) {
  return (
    <div role="note" className={`rounded-xl border p-4 text-sm ${style}`}>
      <div className="mb-1.5 flex items-center gap-2 font-semibold"><Icon size={16} aria-hidden />{title}</div>
      <div className="space-y-3 leading-6">{children}</div>
    </div>
  );
}

export function Fold({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="group/fold text-xs text-zinc-500">
      <summary className="flex w-fit cursor-pointer list-none items-center gap-1 py-0.5 select-none hover:text-zinc-800 [&::-webkit-details-marker]:hidden">
        <ChevronRight size={14} className="transition-transform group-open/fold:rotate-90" aria-hidden />
        {title}
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}

function Segmented({ label, options, value, onChange }: { label: string; options: string[]; value: string; onChange: (v: string) => void }) {
  return (
    <div role="group" aria-label={label} className="flex w-fit rounded-md bg-zinc-100 p-0.5 text-xs">
      {options.map((o) => (
        <button key={o} type="button" aria-pressed={o === value} onClick={() => onChange(o)} className={`rounded px-2.5 py-1 whitespace-nowrap ${o === value ? "bg-white font-medium shadow-xs" : "text-zinc-500"}`}>{o}</button>
      ))}
    </div>
  );
}

export function AttrBasis({ basis }: { basis: Basis }) {
  const m = basis.metrics[0];
  const b = basis.baseline;
  const excluded = Object.entries(b?.excluded ?? {}).map(([r, days]) => `${r} ${days.map((d) => d.slice(5)).join("、")}`);
  const rows: [string, ReactNode][] = [
    ["指标口径", <><span className="font-medium text-zinc-900">{m.name}</span>（{m.formula}）：{m.description}</>],
    ["本期", `${periodText(basis.period)}（${span(basis.period.start, basis.period.end)} 天）`],
  ];
  if (b) {
    rows.push(["对比基期", (
      <>
        <span className="font-medium text-zinc-900">{periodText(b)}</span>
        ，本期之前 4 周，按星期几对齐{isRatio(m.key) ? "，用合计值相除" : "求日均后合计"}
        {excluded.length > 0 && `，已剔除已知异常日（${excluded.join("；")}）`}。
        <span className="text-zinc-500">与问数的环比口径不同。</span>
      </>
    )]);
  }
  const filters = basis.filters.map((f) => `${f.name}：${f.values.join("、")}`).join("；") || "不限";
  rows.push(["筛选范围", `${filters}（数据权限：${basis.scope}）`]);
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

function Factors({ result }: { result: Breakdown }) {
  const [view, setView] = useState("图表");
  const m = result.metric;
  const ratio = isRatio(m);
  const main = result.dims.find((d) => d.key === result.main);
  return (
    <Block title={ratio ? "结构与比率拆解" : "因子拆解"} extra={<Segmented label="拆解视图" options={["图表", "表格"]} value={view} onChange={setView} />}>
      {main && <p className="-mt-2 text-xs text-zinc-500">按{main.name}拆分</p>}
      {view === "图表" ? (
        <Suspense fallback={<div className="h-64" />}><Waterfall result={result} /></Suspense>
      ) : (
        <div className="overflow-x-auto">
          <table aria-label="因子拆解明细" className="w-full text-xs tabular-nums sm:text-sm">
            <thead className="text-xs text-zinc-500">
              <tr className="border-b border-zinc-200">
                <th className="py-2 text-left font-medium">因子</th>
                {!ratio && <><th className="py-2 pl-2 text-right font-medium">基期</th><th className="py-2 pl-2 text-right font-medium">本期</th></>}
                <th className="py-2 pl-2 text-right font-medium">贡献</th>
              </tr>
            </thead>
            <tbody>
              {result.factors.map((f) => (
                <tr key={f.key} className="border-b border-zinc-100">
                  <td className="py-2 whitespace-nowrap">{f.name}</td>
                  {!ratio && <><td className="py-2 pl-2 text-right text-zinc-500">{f.before}</td><td className="py-2 pl-2 text-right">{f.after}</td></>}
                  <td className={`py-2 pl-2 text-right whitespace-nowrap ${tone(f.value, m)}`}>{delta(f.value, m)}</td>
                </tr>
              ))}
              <tr className="font-medium">
                <td className="py-2">合计</td>
                {!ratio && <><td className="py-2 pl-2 text-right text-zinc-500">{show(result.before, m)}</td><td className="py-2 pl-2 text-right">{show(result.after, m)}</td></>}
                <td className={`py-2 pl-2 text-right whitespace-nowrap ${tone(result.change, m)}`}>{delta(result.change, m)}</td>
              </tr>
            </tbody>
          </table>
          {(m === "refund_rate" || result.zero) && (
            <p className="text-xs text-zinc-400">{m === "refund_rate" ? "退款率上升表示变差。" : `存在零值，变化全部记在${result.factors[0].name}。`}</p>
          )}
        </div>
      )}
    </Block>
  );
}

function Dimensions({ result }: { result: Breakdown }) {
  const [picked, setPicked] = useState(result.dims[0]?.name ?? "");
  const [all, setAll] = useState(false);
  const m = result.metric;
  const dim = result.dims.find((d) => d.name === picked) ?? result.dims[0];
  if (!dim) return null;
  const max = Math.max(...dim.rows.map((r) => Math.abs(r.value))) || 1;
  const rows = all ? dim.rows : dim.rows.slice(0, 4);
  return (
    <Block title="维度贡献" extra={result.dims.length > 1 ? <Segmented label="拆分维度" options={result.dims.map((d) => d.name)} value={dim.name} onChange={(v) => { setPicked(v); setAll(false); }} /> : <span className="text-xs text-zinc-500">按{dim.name}</span>}>
      <ul aria-label={`按${dim.name}的贡献`} className="space-y-2.5">
        {rows.map((r) => (
          <li key={r.name} className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 text-sm tabular-nums sm:grid-cols-[6.5rem_1fr_7.5rem]">
            <span className="truncate" title={r.name}>{r.name}</span>
            <span className={`text-right font-medium whitespace-nowrap sm:order-2 ${tone(r.value, m)}`}>{delta(r.value, m)}</span>
            <div className="col-span-2 h-1.5 rounded-full bg-zinc-100 sm:order-1 sm:col-span-1">
              <div className={`h-full rounded-full ${r.value > 0 ? "bg-red-400" : "bg-emerald-400"}`} style={{ width: `${(Math.abs(r.value) / max) * 100}%` }} />
            </div>
            <div className="col-span-2 flex flex-wrap justify-between gap-x-3 text-xs text-zinc-500 sm:order-3 sm:col-start-2">
              <span>{show(r.before, m)} → {show(r.after, m)}</span>
              {r.mix !== null && r.rate !== null
                ? <span>结构 {delta(r.mix, m, true)} · 比率 {delta(r.rate, m, true)}</span>
                : Math.abs(result.change) >= 1 && <span>占总变化 {Math.round((r.value / result.change) * 100)}%</span>}
            </div>
          </li>
        ))}
      </ul>
      {Math.abs(dim.unallocated) >= 0.00005 && <p className="text-xs text-zinc-500">未分摊 {delta(dim.unallocated, m)}</p>}
      {dim.rows.length > 4 && (
        <button type="button" onClick={() => setAll(!all)} className="text-xs text-blue-700 hover:underline">{all ? "收起" : `展开其余 ${dim.rows.length - 4} 项`}</button>
      )}
    </Block>
  );
}

function EvidenceList({ a, onOpen }: { a: Attribution; onOpen?: (id: string) => void }) {
  const [all, setAll] = useState(false);
  if (!a.calls.length) return null;
  const shown = all ? a.evidence : a.evidence.slice(0, 5);
  const empty = [...new Set(a.calls.filter((c) => !c.evidence.length).map((c) => c.name))];
  return (
    <Block title="证据" extra={<span className="text-xs text-zinc-500">取证 {a.calls.length} / {a.maxSteps ?? 6} 步</span>}>
      {shown.length > 0 && (
        <ul className="divide-y divide-zinc-100 rounded-lg border border-zinc-200">
          {shown.map((e) => {
            const cited = a.cited.includes(e.id);
            return (
              <li key={e.id} className="space-y-1 px-3 py-2.5 text-sm">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                  <span className="font-mono text-zinc-400">{e.id}</span>
                  <span className="rounded bg-zinc-100 px-1.5 py-0.5 text-zinc-700">{e.toolName}</span>
                  <span className="text-zinc-500">{e.target}</span>
                  <span className={`ml-auto ${cited ? "font-medium text-blue-700" : e.passed ? "text-zinc-600" : "text-zinc-400"}`}>{cited ? "支持主因" : e.passed ? "满足条件" : "不满足条件"}</span>
                </div>
                <p className="leading-6 text-zinc-700">
                  {e.text}
                  {onOpen && <button type="button" aria-label={`查看证据 ${e.id}`} onClick={() => onOpen(e.id)} className="ml-2 text-xs whitespace-nowrap text-blue-700 hover:underline">明细</button>}
                </p>
              </li>
            );
          })}
        </ul>
      )}
      {a.evidence.length > 5 && (
        <button type="button" onClick={() => setAll(!all)} className="text-xs text-blue-700 hover:underline">{all ? "收起" : `展开其余 ${a.evidence.length - 5} 条`}</button>
      )}
      {empty.length > 0 && <p className="text-xs text-zinc-500">{empty.join("、")}：没有发现相关线索。</p>}
    </Block>
  );
}

const VERDICT = {
  supported: ["成立", "bg-blue-50 text-blue-700"],
  excluded: ["排除", "bg-zinc-100 text-zinc-600"],
  untested: ["未取证", "border border-dashed border-zinc-300 text-zinc-400"],
};

function Process({ a }: { a: Attribution }) {
  const trace = a.trace ?? [];
  if (!a.hypotheses.length && !trace.length) return null;
  return (
    <div className="space-y-1.5">
      {a.hypotheses.length > 0 && (
        <Fold title={`假设清单 · ${a.hypotheses.length} 条`}>
          <ul aria-label="假设清单" className="space-y-2 pl-4">
            {a.hypotheses.map((h) => {
              const refs = a.evidence.filter((e) => e.cause === h.cause).map((e) => e.id);
              return (
                <li key={h.cause} className="flex flex-wrap items-center gap-2 leading-5">
                  <span className={`w-12 shrink-0 rounded text-center ${VERDICT[h.status][1]}`}>{VERDICT[h.status][0]}</span>
                  <span className="font-medium text-zinc-800">{h.name}</span>
                  <span className="text-zinc-600">{h.note}</span>
                  {refs.length > 0 && <span className="font-mono text-zinc-400">{refs.join("、")}</span>}
                </li>
              );
            })}
          </ul>
        </Fold>
      )}
      {trace.length > 0 && (
        <Fold title={`分析过程 · ${trace.length} 步 · ${spent(trace.reduce((s, x) => s + x.ms, 0))}`}>
          <ol aria-label="分析过程" className="ml-1.5 space-y-1.5 border-l border-zinc-200 pl-4">
            {trace.map((s, i) => (
              <li key={i} className="flex items-baseline gap-2">
                {s.ok ? <Check size={12} className="shrink-0 self-center text-blue-600" aria-hidden /> : <X size={12} className="shrink-0 self-center text-rose-500" aria-label="未通过" />}
                <span className="min-w-0 flex-1 text-zinc-700">{s.name}{s.note && <span className="ml-2 text-zinc-400">{s.note}</span>}</span>
                <span className="shrink-0 tabular-nums">{spent(s.ms)}</span>
              </li>
            ))}
          </ol>
        </Fold>
      )}
    </div>
  );
}

/** 归因结果正文，工作台卡片和异常详情共用。 */
export function AttrBody({ a, basis, text, onOpen, retry, action }: { a: Attribution; basis?: Basis; text: string; onOpen?: (id: string) => void; retry?: ReactNode; action?: ReactNode }) {
  const b = a.breakdown;
  const samples = basis?.baseline?.samples ?? [];
  const least = basis?.baseline?.minSamples ?? 2;
  const main = a.evidence.find((e) => e.id === a.cited[0]);
  const why = text.split("原因未确认：")[1] ?? text;
  return (
    <>
      {basis && <AttrBasis basis={basis} />}
      {a.status === "insufficient" && (
        <>
          <AttrNotice icon={DatabaseZap} title="数据不足" tone="border-zinc-200 bg-zinc-50 text-zinc-800"><p>{a.problem ?? text}</p></AttrNotice>
          {samples.length > 0 && (
            <Block title="基期各星期的有效天数" extra={<span className="text-xs text-zinc-500">每个星期几至少 {least} 天</span>}>
              <ul aria-label="基期有效天数" className="grid grid-cols-4 gap-1.5 sm:grid-cols-7">
                {samples.map((s) => (
                  <li key={s.day} className={`rounded-md px-1 py-1.5 text-center text-xs ${s.count < least ? "bg-amber-50 text-amber-800 ring-1 ring-amber-200" : "bg-zinc-50 text-zinc-600"}`}>
                    <div>{s.day}</div>
                    <div className="font-medium tabular-nums">{s.count} 天</div>
                  </li>
                ))}
              </ul>
            </Block>
          )}
        </>
      )}
      {a.status === "invalid" && (
        <AttrNotice icon={TriangleAlert} title="复核未通过" tone="border-amber-200 bg-amber-50 text-amber-900">
          <p>{text}</p>
          {retry}
        </AttrNotice>
      )}
      {(a.status === "ok" || a.status === "unknown") && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-zinc-500">主因</span>
            <CauseBadge cause={a.cause} name={a.causeName ?? ""} />
            {main && <span className="text-zinc-600">{main.target}</span>}
          </div>
          <p data-testid="conclusion" className="text-[15px] leading-7 text-zinc-800">{a.status === "ok" ? a.reason : why}</p>
          {a.status === "unknown" && (
            <p className="flex gap-2 rounded-lg bg-zinc-100 px-3 py-2 text-xs leading-5 text-zinc-700">
              <CircleHelp size={14} className="mt-0.5 shrink-0" aria-hidden />
              没有足够证据时不猜测原因。拆解结果仍然有效，可结合线下信息继续排查。
            </p>
          )}
        </div>
      )}
      {(a.status === "ok" || a.status === "unknown") && action}
      {b && (
        <>
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums" title={a.headline}>
            <span className="text-2xl font-semibold tracking-tight">{show(b.after, b.metric)}</span>
            <span className={`text-sm font-medium ${tone(b.change, b.metric)}`}>{change(b.after, b.before, b.metric)}</span>
            <span className="text-xs text-zinc-500">基期 {show(b.before, b.metric)}</span>
          </div>
          <Factors result={b} />
          <Dimensions result={b} />
        </>
      )}
      <EvidenceList a={a} onOpen={onOpen} />
      <Process a={a} />
    </>
  );
}
