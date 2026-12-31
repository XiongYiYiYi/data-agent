import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useState } from "react";

import type { AttrOptions, IdentityResponse } from "../../api/generated";
import { fetchAttrOptions } from "../../api/workbench";
import { addDays, DIM_NAMES, launchText, METRIC_NAMES, rangeError, type AttrMetric, type Launch } from "./attribution";

const field = "w-full min-w-0 rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm text-zinc-900 disabled:bg-zinc-50 disabled:text-zinc-500";

interface Props { identity: IdentityResponse; disabled: boolean; onRun: (question: string) => void; onClose: () => void }

export function Launcher(props: Props) {
  const options = useQuery({ queryKey: ["workbench", props.identity.id, "attr-options"], queryFn: fetchAttrOptions, staleTime: 60_000, retry: 1 });
  if (options.data) return <Form {...props} options={options.data} />;
  return (
    <div className="rounded-xl border border-zinc-200 bg-white p-4 text-sm text-zinc-500">
      {options.isError ? <span role="alert">可选条件读取失败。<button type="button" className="underline" onClick={() => void options.refetch()}>重试</button></span> : "正在读取可选条件…"}
    </div>
  );
}

function Form({ identity, options, disabled, onRun, onClose }: Props & { options: AttrOptions }) {
  const [q, setQ] = useState<Launch>({ metric: "gmv", start: options.defaultStart, end: options.dataEnd, filters: {} });
  const error = rangeError(q.start, q.end, options.dataStart, options.dataEnd, options.maxDays);
  const own = identity.scope !== "all";
  const pick = (d: string, v: string) => setQ({ ...q, filters: { ...q.filters, [d]: v || undefined } });
  const choose = (metric: AttrMetric) => setQ({ ...q, metric, filters: metric === "conversion_rate" ? { ...q.filters, product: undefined } : q.filters });
  const date = (key: "start" | "end", label: string) => (
    <label className="space-y-1 text-xs text-zinc-500"><span>{label}</span>
      <input type="date" className={field} min={options.dataStart ?? undefined} max={options.dataEnd} value={q[key]} onChange={(e) => setQ({ ...q, [key]: e.target.value })} />
    </label>
  );
  return (
    <form aria-label="发起归因" className="space-y-3 rounded-xl border border-zinc-200 bg-white p-4 shadow-xs" onSubmit={(e) => { e.preventDefault(); if (!error && !disabled) onRun(launchText(q)); }}>
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">发起归因</h2>
        <button type="button" aria-label="收起" onClick={onClose} className="text-zinc-500"><X size={16} /></button>
      </div>
      <div role="group" aria-label="指标" className="flex gap-2">
        {(Object.keys(METRIC_NAMES) as AttrMetric[]).map((m) => (
          <button key={m} type="button" aria-pressed={q.metric === m} onClick={() => choose(m)} className="flex-1 rounded-lg border border-zinc-200 py-1.5 text-sm aria-pressed:border-blue-500 aria-pressed:bg-blue-50 aria-pressed:text-blue-700">{METRIC_NAMES[m]}</button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-[1fr_1fr_auto]">
        {date("start", "开始日期")}
        {date("end", "结束日期")}
        <div className="col-span-2 flex items-end gap-1.5 sm:col-span-1">
          {[7, 14].map((n) => <button key={n} type="button" onClick={() => setQ({ ...q, start: addDays(options.dataEnd, 1 - n), end: options.dataEnd })} className="rounded-lg border border-zinc-200 px-2.5 py-1.5 text-xs text-zinc-600 hover:bg-zinc-50">近 {n} 天</button>)}
        </div>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {Object.entries(options.filters).map(([d, values]) => {
          const locked = d === "region" && own;
          return (
            <label key={d} className="space-y-1 text-xs text-zinc-500">
              <span>{DIM_NAMES[d]}</span>
              <select aria-label={DIM_NAMES[d]} className={field} value={locked ? values[0] ?? "" : q.filters[d] ?? ""} disabled={locked || (d === "product" && q.metric === "conversion_rate")} onChange={(e) => pick(d, e.target.value)}>
                {!locked && <option value="">全部</option>}
                {values.map((o) => <option key={o}>{o}</option>)}
              </select>
            </label>
          );
        })}
      </div>
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-zinc-400">默认近 7 天，最长 {options.maxDays} 天。</p>
        <button type="submit" disabled={Boolean(error) || disabled} className="shrink-0 rounded-lg bg-blue-600 px-4 py-1.5 text-sm text-white disabled:opacity-40">开始分析</button>
      </div>
    </form>
  );
}
