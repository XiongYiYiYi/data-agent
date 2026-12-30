import { ChevronRight, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import type { Cause } from "./calc";

const CAUSE_STYLE: Record<Cause, string> = {
  缺货: "bg-blue-50 text-blue-800 ring-blue-200",
  投放削减: "bg-blue-50 text-blue-800 ring-blue-200",
  商品质量问题: "bg-blue-50 text-blue-800 ring-blue-200",
  活动变化: "bg-blue-50 text-blue-800 ring-blue-200",
  原因未确认: "bg-zinc-100 text-zinc-700 ring-zinc-300",
};

export function CauseBadge({ cause }: { cause: Cause }) {
  return <span data-testid="cause" className={`inline-block rounded-md px-2 py-0.5 text-sm font-medium whitespace-nowrap ring-1 ring-inset ${CAUSE_STYLE[cause]}`}>{cause}</span>;
}

export function Notice({ icon: Icon, title, tone, children }: { icon: LucideIcon; title: string; tone: string; children: ReactNode }) {
  return (
    <div role="note" className={`rounded-xl border p-4 text-sm ${tone}`}>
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

export function Segmented<T extends string>({ label, options, value, onChange }: { label: string; options: readonly T[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex w-fit rounded-md bg-zinc-100 p-0.5 text-xs">
      {options.map((o) => (
        <button key={o} type="button" aria-pressed={o === value} onClick={() => onChange(o)} className={`rounded px-2.5 py-1 whitespace-nowrap ${o === value ? "bg-white font-medium shadow-xs" : "text-zinc-500"}`}>{o}</button>
      ))}
    </div>
  );
}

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
