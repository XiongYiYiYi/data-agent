import { FileSearch } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

import { metricOf } from "../catalog";
import { DATA_END, delta, isRatio, rangeText, show } from "./calc";
import type { Analysis } from "./data";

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

export function BasisPanel({ a, focus }: { a?: Analysis; focus?: string }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focus) box.current?.querySelector(`[data-evidence="${focus}"]`)?.scrollIntoView({ block: "nearest" });
  }, [focus, a]);

  if (!a) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center text-sm text-zinc-400">
        <FileSearch size={28} aria-hidden />
        发起归因后，这里会显示基期、拆解明细和证据
      </div>
    );
  }
  const { query: q, baseline: b, result } = a;
  const m = metricOf(q.metric);
  const spec = { intent: "attribution", metric: q.metric, period: [q.start, q.end], baseline: [b.from, b.to], filters: { region: q.region, channel: q.channel, product: q.product } };

  return (
    <div ref={box} className="space-y-5 p-4 text-sm">
      <p className="font-medium break-words">{a.question}</p>
      <Section title="指标">
        <div className="rounded-lg border border-zinc-200 p-3">
          <div className="font-medium">{m.name}</div>
          <div className="mt-1 text-blue-700">{m.formula}</div>
          <p className="mt-1 text-xs leading-5 text-zinc-500">{m.definition}</p>
        </div>
      </Section>
      <Section title="分析条件">
        <Facts items={[
          ["本期", rangeText(q.start, q.end)],
          ["基期", rangeText(b.from, b.to)],
          ["剔除日期", b.excluded.join("、") || "无"],
          ["最少有效样本", `${Math.min(...b.samples.map((s) => s.count))} 天 / 星期`],
          ["筛选范围", a.filters],
          ["数据权限", a.permission],
          ["数据截至", DATA_END],
        ]} />
      </Section>
      {result && (
        <Section title="拆解明细">
          <p className="text-xs leading-5 text-zinc-600">{result.method}。{result.zero && `因子为零，变化全部记在${result.factors[0].name}。`}</p>
          <table className="w-full text-xs tabular-nums">
            <tbody>
              <tr className="border-b border-zinc-100"><td className="py-1.5 text-zinc-600">基期</td><td className="text-right">{show(result.before, q.metric)}</td></tr>
              {result.factors.map((f) => (
                <tr key={f.name} className="border-b border-zinc-100">
                  <td className="py-1.5 text-zinc-600">{f.name}{!isRatio(q.metric) && <div className="text-zinc-400">{f.before} → {f.after}</div>}</td>
                  <td className="text-right whitespace-nowrap">{delta(f.value, q.metric)}</td>
                </tr>
              ))}
              <tr className="font-medium"><td className="py-1.5">本期</td><td className="text-right">{show(result.after, q.metric)}</td></tr>
            </tbody>
          </table>
        </Section>
      )}
      {a.evidence.length > 0 && (
        <Section title="证据明细">
          {a.evidence.map((e) => (
            <div key={e.id} data-evidence={e.id} className={`scroll-my-4 space-y-2 rounded-lg border p-3 ${focus === e.id ? "border-blue-400 bg-blue-50/40" : "border-zinc-200"}`}>
              <div className="flex items-baseline gap-2 text-xs"><span className="font-mono text-zinc-400">{e.id}</span><span className="font-medium">{e.tool}</span><span className="text-zinc-500">{e.target}</span></div>
              <Facts items={e.facts} />
              <div className="font-mono text-[11px] text-zinc-400">{e.table}</div>
            </div>
          ))}
        </Section>
      )}
      <Section title="结构化请求">
        <pre className={code}>{`{\n${Object.entries(spec).map(([k, v]) => `  "${k}": ${JSON.stringify(v)}`).join(",\n")}\n}`}</pre>
      </Section>
    </div>
  );
}
