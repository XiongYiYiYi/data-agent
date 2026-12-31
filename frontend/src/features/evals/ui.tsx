import type { ReactNode } from "react";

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

export function Segmented<T extends string>({ label, options, value: current, onChange }: { label: string; options: readonly T[]; value: T; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex w-fit max-w-full flex-wrap rounded-md bg-zinc-200/70 p-0.5 text-xs">
      {options.map((o) => (
        <button key={o} type="button" aria-pressed={o === current} onClick={() => onChange(o)} className={`rounded px-2.5 py-1 whitespace-nowrap ${o === current ? "bg-white font-medium shadow-xs" : "text-zinc-600"}`}>{o}</button>
      ))}
    </div>
  );
}

export function Failed({ text, retry }: { text: string; retry: () => void }) {
  return <p role="alert" className="py-10 text-center text-sm text-rose-700">{text}<button type="button" className="underline" onClick={retry}>重试</button></p>;
}
