import { useQuery } from "@tanstack/react-query";
import { FileSearch } from "lucide-react";
import type { ReactNode } from "react";

import { fetchQueryResult } from "../../api/workbench";
import { AttrPanel } from "./AttrPanel";
import { periodText, type Turn } from "./model";

const PREVIEW_ROWS = 7;
const code = "max-h-80 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-zinc-900 p-3 font-mono text-[11px] leading-5 text-zinc-100";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold text-zinc-500">{title}</h3>
      {children}
    </section>
  );
}

export function EvidencePanel({ turn, userId, focus }: { turn?: Turn; userId: string; focus?: { id: string } }) {
  if (turn?.attribution && turn.basis) return <AttrPanel a={turn.attribution} basis={turn.basis} question={turn.question} userId={userId} focus={focus} />;
  return <QueryPanel turn={turn} userId={userId} />;
}

function QueryPanel({ turn, userId }: { turn?: Turn; userId: string }) {
  const queryId = turn?.table?.queryId;
  const stored = useQuery({
    queryKey: ["workbench", userId, "query", queryId],
    queryFn: () => fetchQueryResult(queryId!),
    enabled: Boolean(queryId),
    // 已落库的查询结果不会再变。
    staleTime: Infinity,
    retry: 1,
  });

  if (!turn?.table || !turn.basis) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center text-sm text-zinc-400">
        <FileSearch size={28} aria-hidden />
        提问后，这里会显示查询条件和原始结果
      </div>
    );
  }
  const { table, basis } = turn;
  const dims = table.columns.filter((c) => !c.unit);
  const metrics = table.columns.filter((c) => c.unit && !c.key.includes("__"));
  const metric = metrics[0];
  // 没有拆分维度时逐个列出指标，否则只预览第一个指标。
  const preview = !metric
    ? []
    : dims.length === 0
      ? metrics.map((m) => [m.label, table.display[0]?.[m.key]])
      : table.display.slice(0, PREVIEW_ROWS).map((row) => [dims.map((d) => row[d.key]).join(" · "), row[metric.key]]);
  const facts: [string, string][] = [["时间范围", periodText(basis.period)]];
  if (basis.previousPeriod) facts.push(["对比期", periodText(basis.previousPeriod)]);
  if (basis.baseline) facts.push(["基期", periodText(basis.baseline)]);
  for (const f of basis.filters) facts.push([f.name, f.values.join("、")]);
  facts.push(["数据权限", basis.scope], ["数据截至", basis.dataAsOf]);

  return (
    <div className="space-y-5 p-4 text-sm">
      <p className="font-medium break-words text-zinc-900">{turn.question}</p>
      <Section title="指标">
        {basis.metrics.map((m) => (
          <div key={m.key} className="rounded-lg border border-zinc-200 p-3">
            <div className="font-medium">{m.name}</div>
            <div className="mt-1 text-blue-700">{m.formula}</div>
            <p className="mt-1 text-xs leading-5 text-zinc-500">{m.description}</p>
          </div>
        ))}
      </Section>
      <Section title="查询条件">
        <dl className="grid grid-cols-[4rem_1fr] gap-x-3 gap-y-1 text-xs leading-5">
          {facts.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-zinc-500">{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </Section>
      {metric && table.display.length > 0 && (
        <Section title={dims.length > 0 && metrics.length > 1 ? `查询结果 · ${metric.label}` : "查询结果"}>
          <table className="w-full text-xs tabular-nums">
            <tbody>
              {preview.map(([label, value], i) => (
                <tr key={i} className="border-b border-zinc-100">
                  <td className="py-1.5 text-zinc-600">{label}</td>
                  <td className="py-1.5 text-right whitespace-nowrap">{value}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {table.display.length > PREVIEW_ROWS && <p className="text-xs text-zinc-400">共 {table.display.length} 行，完整结果见卡片中的表格</p>}
        </Section>
      )}
      {stored.isPending && queryId && <p className="text-xs text-zinc-400">正在读取查询语句…</p>}
      {stored.isError && (
        <p role="alert" className="text-xs text-rose-700">
          查询语句读取失败。
          <button type="button" className="ml-1 underline" onClick={() => void stored.refetch()}>重试</button>
        </p>
      )}
      {stored.data && (
        <>
          <Section title="结构化查询">
            <pre className={code} data-testid="query-spec">
              {`{\n${Object.entries(stored.data.querySpec).filter(([, v]) => v !== null).map(([k, v]) => `  "${k}": ${JSON.stringify(v)}`).join(",\n")}\n}`}
            </pre>
          </Section>
          <Section title="生成的 SQL">
            <pre className={code} data-testid="query-sql">{stored.data.sqlText}</pre>
          </Section>
        </>
      )}
    </div>
  );
}
