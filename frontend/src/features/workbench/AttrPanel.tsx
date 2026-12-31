import { useQuery } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { fetchQueryResult } from "../../api/workbench";
import { delta, isRatio, show, type Attribution } from "./attribution";
import { periodText, type Basis } from "./model";

const code = "max-h-80 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-zinc-900 p-3 font-mono text-[11px] leading-5 text-zinc-100";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold text-zinc-500">{title}</h3>
      {children}
    </section>
  );
}

function Facts({ items }: { items: [string, string][] }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs leading-5 tabular-nums">
      {items.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-zinc-500">{k}</dt>
          <dd className="text-right">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Queries({ ids, userId }: { ids: string[]; userId: string }) {
  const [index, setIndex] = useState(0);
  const id = ids[Math.min(index, ids.length - 1)];
  const stored = useQuery({ queryKey: ["workbench", userId, "query", id], queryFn: () => fetchQueryResult(id), staleTime: Infinity, retry: 1 });
  const rows = (stored.data?.result.rows as unknown[] | undefined)?.length;
  return (
    <Section title={`执行的查询 · ${ids.length} 次`}>
      <select aria-label="选择查询" value={index} onChange={(e) => setIndex(Number(e.target.value))} className="w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-xs">
        {ids.map((q, i) => <option key={q} value={i}>第 {i + 1} 次查询</option>)}
      </select>
      {stored.isPending && <p className="text-xs text-zinc-400">正在读取查询语句…</p>}
      {stored.isError && <p role="alert" className="text-xs text-rose-700">查询语句读取失败。<button type="button" className="underline" onClick={() => void stored.refetch()}>重试</button></p>}
      {stored.data && (
        <>
          <p className="text-xs text-zinc-500">返回 {rows ?? 0} 行</p>
          <pre className={code} data-testid="query-spec">{JSON.stringify(Object.fromEntries(Object.entries(stored.data.querySpec).filter(([, v]) => v !== null)), null, 1)}</pre>
          <pre className={code} data-testid="query-sql">{stored.data.sqlText}</pre>
        </>
      )}
    </Section>
  );
}

export function AttrPanel({ a, basis, question, userId, focus }: { a: Attribution; basis: Basis; question: string; userId: string; focus?: { id: string } }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focus) box.current?.querySelector(`[data-evidence="${focus.id}"]`)?.scrollIntoView({ block: "nearest" });
  }, [focus]);

  const b = basis.baseline;
  const m = a.metric;
  const result = a.breakdown;
  const excluded = Object.entries(b?.excluded ?? {}).map(([r, days]) => `${r} ${days.join("、")}`).join("；");
  const samples = b?.samples ?? [];
  const facts: [string, string][] = [["本期", periodText(basis.period)]];
  if (b) facts.push(["基期", periodText(b)], ["剔除日期", excluded || "无"]);
  if (samples.length) facts.push(["最少有效样本", `${Math.min(...samples.map((s) => s.count))} 天 / 星期`]);
  facts.push(["筛选范围", a.scope], ["数据权限", basis.scope], ["数据截至", basis.dataAsOf]);
  const spec = { intent: "attribution", metric: m, period: [a.period.start, a.period.end], baseline: b ? [b.start, b.end] : null, filters: a.filters };
  const ids = [...new Set([...(a.queryIds ?? []), ...a.evidence.flatMap((e) => e.queryIds ?? [])])];

  return (
    <div ref={box} className="space-y-5 p-4 text-sm">
      <p className="font-medium break-words">{question}</p>
      <Section title="指标">
        {basis.metrics.map((x) => (
          <div key={x.key} className="rounded-lg border border-zinc-200 p-3">
            <div className="font-medium">{x.name}</div>
            <div className="mt-1 text-blue-700">{x.formula}</div>
            <p className="mt-1 text-xs leading-5 text-zinc-500">{x.description}</p>
          </div>
        ))}
      </Section>
      <Section title="分析条件"><Facts items={facts} /></Section>
      {result && (
        <Section title="拆解明细">
          <p className="text-xs leading-5 text-zinc-600">{result.method}。{result.zero && `因子为零，变化全部记在${result.factors[0].name}。`}</p>
          <table className="w-full text-xs tabular-nums">
            <tbody>
              <tr className="border-b border-zinc-100"><td className="py-1.5 text-zinc-600">基期</td><td className="text-right">{show(result.before, m)}</td></tr>
              {result.factors.map((f) => (
                <tr key={f.key} className="border-b border-zinc-100">
                  <td className="py-1.5 text-zinc-600">{f.name}{!isRatio(m) && <div className="text-zinc-400">{f.before} → {f.after}</div>}</td>
                  <td className="text-right whitespace-nowrap">{delta(f.value, m)}</td>
                </tr>
              ))}
              <tr className="font-medium"><td className="py-1.5">本期</td><td className="text-right">{show(result.after, m)}</td></tr>
            </tbody>
          </table>
        </Section>
      )}
      {a.evidence.length > 0 && (
        <Section title="证据明细">
          {a.evidence.map((e) => (
            <div key={e.id} data-evidence={e.id} className={`scroll-my-4 space-y-2 rounded-lg border p-3 ${focus?.id === e.id ? "border-blue-400 bg-blue-50/40" : "border-zinc-200"}`}>
              <div className="flex flex-wrap items-baseline gap-2 text-xs"><span className="font-mono text-zinc-400">{e.id}</span><span className="font-medium">{e.toolName}</span><span className="text-zinc-500">{e.target}</span></div>
              {e.details ? <Facts items={e.details} /> : <p className="text-xs leading-5">{e.text}</p>}
              <ul className="space-y-1 border-t border-zinc-100 pt-2 text-xs leading-5 text-zinc-600">
                {e.checks.map((c) => (
                  <li key={c.key} className="flex gap-1.5">
                    {c.passed ? <Check size={12} className="mt-1 shrink-0 text-blue-600" aria-label="满足" /> : <X size={12} className="mt-1 shrink-0 text-rose-500" aria-label="不满足" />}
                    {c.label}
                  </li>
                ))}
              </ul>
              {e.table && <div className="font-mono text-[11px] text-zinc-400">{e.table}</div>}
              {!!e.queryIds?.length && <div className="text-[11px] text-zinc-400">来自第 {e.queryIds.map((q) => ids.indexOf(q) + 1).join("、")} 次查询</div>}
            </div>
          ))}
        </Section>
      )}
      <Section title="结构化请求">
        <pre className={code}>{`{\n${Object.entries(spec).map(([k, v]) => `  "${k}": ${JSON.stringify(v)}`).join(",\n")}\n}`}</pre>
      </Section>
      {ids.length > 0 && <Queries key={ids[0]} ids={ids} userId={userId} />}
    </div>
  );
}
