import { FileSearch } from "lucide-react";
import type { ReactNode } from "react";

import { metricOf } from "./catalog";
import { formatValue } from "./format";
import type { Answer } from "./mock";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold text-zinc-500">{title}</h3>
      {children}
    </section>
  );
}

export function EvidencePanel({ answer, question }: { answer?: Answer; question?: string }) {
  if (!answer) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center text-sm text-zinc-400">
        <FileSearch size={28} aria-hidden />
        提问后，这里会显示查询条件和原始结果
      </div>
    );
  }
  const { query } = answer;
  const metric = metricOf(query.metric);
  const spec = {
    metrics: [query.metric],
    dimensions: [query.dimension],
    filters: query.region ? [{ dimension: "区域", op: "eq", value: query.region }] : [],
    time_range: answer.range,
    compare: "previous_period",
  };
  const code = "whitespace-pre-wrap break-all rounded-lg bg-zinc-900 p-3 font-mono text-[11px] leading-5 text-zinc-100";

  return (
    <div className="space-y-5 p-4 text-sm">
      <p className="font-medium text-zinc-900">{question}</p>
      <Section title="指标">
        <div className="rounded-lg border border-zinc-200 p-3">
          <div className="font-medium">{metric.name}</div>
          <div className="mt-1 text-blue-700">{metric.formula}</div>
          <p className="mt-1 text-xs leading-5 text-zinc-500">{metric.definition}</p>
        </div>
      </Section>
      <Section title="查询结果">
        <table className="w-full text-xs tabular-nums">
          <tbody>
            {answer.points.slice(0, 7).map((p) => (
              <tr key={p.label} className="border-b border-zinc-100">
                <td className="py-1.5 text-zinc-600">{p.label}</td>
                <td className="py-1.5 text-right">{formatValue(p.value, metric.unit)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {answer.points.length > 7 && <p className="text-xs text-zinc-400">共 {answer.points.length} 行，完整结果见卡片中的表格</p>}
      </Section>
      <Section title="结构化查询">
        <pre className={code}>{`{\n${Object.entries(spec).map(([k, v]) => `  "${k}": ${JSON.stringify(v)}`).join(",\n")}\n}`}</pre>
      </Section>
      <Section title="生成的 SQL（示意）">
        <pre className={code}>{answer.sql}</pre>
      </Section>
    </div>
  );
}
