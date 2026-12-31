import { ArrowLeft, Check, X } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";

import type { Check as Item, TrialResult } from "../../api/generated";
import { link, tone } from "./labels";

export function Badge({ s }: { s: string }) {
  return <span className={`inline-block rounded-md px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset ${tone(s)}`}>{s}</span>;
}

export const Sha = ({ sha }: { sha: string }) => (
  <code className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-xs text-zinc-700">{sha.slice(0, 7)}</code>
);

export function Page({ title, sub, back, extra, children }: { title: ReactNode; sub?: ReactNode; back?: [string, string]; extra?: ReactNode; children: ReactNode }) {
  return (
    <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-8">
      {back && (
        <Link to={back[0]} className="inline-flex items-center gap-1 text-sm text-zinc-500 hover:text-zinc-900">
          <ArrowLeft size={14} aria-hidden />{back[1]}
        </Link>
      )}
      <div className="flex items-start justify-between gap-6">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold break-words">{title}</h1>
          {sub && <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-zinc-500">{sub}</div>}
        </div>
        {extra && <div className="flex shrink-0 items-center gap-2" data-testid="status">{extra}</div>}
      </div>
      {children}
    </main>
  );
}

export const Missing = ({ to }: { to: string }) => (
  <main className="p-16 text-center text-sm text-zinc-500">
    没有找到这条记录。<Link to={to} className={link}>返回列表</Link>
  </main>
);

export function Panel({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) {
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

export function Checks({ items }: { items: Item[] }) {
  return (
    <ul className="space-y-2">
      {items.map((c) => (
        <li key={c.name} data-testid="check" data-ok={c.ok} className="flex items-start gap-2">
          <span className={`mt-0.5 rounded-full p-0.5 text-white ${c.ok ? "bg-emerald-600" : "bg-rose-600"}`}>
            {c.ok ? <Check size={12} aria-label="通过" /> : <X size={12} aria-label="未通过" />}
          </span>
          <span className="font-medium">{c.name}</span>
          <span className={`ml-auto text-right ${c.ok ? "text-zinc-500" : "text-rose-700"}`}>{c.note}</span>
        </li>
      ))}
    </ul>
  );
}

export function AnswerBox({ label, result, good }: { label: string; result: TrialResult | null; good?: boolean }) {
  if (!result) {
    return (
      <div className="flex items-center justify-center rounded-lg border border-dashed border-zinc-300 p-4 text-zinc-500">
        还没有试跑结果
      </div>
    );
  }
  const how = result.status === "succeeded" ? result.intent ?? "已回答" : result.status;
  return (
    <div role="group" aria-label={label} className={`space-y-2 rounded-lg border p-4 ${good ? "border-emerald-200 bg-emerald-50/40" : "border-zinc-200 bg-zinc-50"}`}>
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className={`font-semibold ${good ? "text-emerald-800" : "text-zinc-600"}`}>{label}</span>
        <span className="text-zinc-500">{how}</span>
      </div>
      <p className="leading-6 whitespace-pre-wrap">{result.text || "（没有回答文本）"}</p>
      {result.rows.length > 0 && (
        <dl className="divide-y divide-zinc-200/70 rounded-md bg-white px-3 tabular-nums">
          {result.rows.slice(0, 8).map((row, i) => (
            <div key={i} className="flex justify-between gap-3 py-1.5">
              <dt className="truncate text-zinc-500">{String(Object.values(row)[0] ?? "")}</dt>
              <dd>{String(Object.values(row).at(-1) ?? "")}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

export function Table({ label, head, children }: { label: string; head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-zinc-200 bg-white">
      <table aria-label={label} className="w-full text-left text-sm [&_td]:px-4 [&_td]:py-3">
        <thead className="border-b border-zinc-200 bg-zinc-50 text-xs text-zinc-500">
          <tr>{head.map((h) => <th key={h} className="px-4 py-2.5 font-medium whitespace-nowrap">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-zinc-100">{children}</tbody>
      </table>
    </div>
  );
}

export function Segmented<T extends string>({ label, options, value, onChange }: { label: string; options: readonly T[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex w-fit max-w-full flex-wrap rounded-md bg-zinc-200/70 p-0.5 text-xs">
      {options.map((o) => (
        <button key={o} type="button" aria-pressed={o === value} onClick={() => onChange(o)} className={`rounded px-2.5 py-1 whitespace-nowrap ${o === value ? "bg-white font-medium shadow-xs" : "text-zinc-600"}`}>{o}</button>
      ))}
    </div>
  );
}

export function Diff({ path, diff }: { path: string; diff: string }) {
  return (
    <div className="overflow-hidden rounded-lg border border-zinc-200">
      <div className="border-b border-zinc-200 bg-zinc-50 px-3 py-1.5 font-mono text-xs text-zinc-500">{path}</div>
      <pre aria-label="配置差异" className="overflow-x-auto py-2 font-mono text-xs leading-5">
        {diff.split("\n").map((line, i) => (
          <div key={i} className={`px-3 ${line.startsWith("+") && !line.startsWith("+++") ? "bg-emerald-50 text-emerald-800" : line.startsWith("-") && !line.startsWith("---") ? "bg-rose-50 text-rose-800" : "text-zinc-600"}`}>
            {line || " "}
          </div>
        ))}
      </pre>
    </div>
  );
}
