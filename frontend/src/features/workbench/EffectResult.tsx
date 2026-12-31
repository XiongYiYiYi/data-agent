import { CircleCheck, CircleHelp, CircleX } from "lucide-react";
import { CartesianGrid, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { Effect, EffectGroup, EffectTrend, Task } from "../../api/generated";
import { AttrNotice } from "./AttrCard";
import { Panel } from "./TaskParts";
import { amount, isRefund, pp, trendData, VERDICTS, type Verdict } from "./tasks";

const TICK = { fontSize: 12, fill: "#71717a" };
const LOOK: Record<Verdict, { icon: typeof CircleCheck; tone: string }> = {
  effective: { icon: CircleCheck, tone: "border-emerald-200 bg-emerald-50 text-emerald-950" },
  ineffective: { icon: CircleX, tone: "border-rose-200 bg-rose-50 text-rose-950" },
  inconclusive: { icon: CircleHelp, tone: "border-zinc-200 bg-zinc-100/70 text-zinc-800" },
};

export function EffectChart({ t, trend }: { t: Task; trend: EffectTrend }) {
  const refund = isRefund(t);
  const { indexed, points } = trendData(trend, t.days);
  if (!points.length) return null;
  const fmt = (v: number) => (refund ? `${Math.round(v * 100)}%` : `${Math.round(v * 10) / 10}`);
  const hasControl = trend.controls.length > 0;
  const names: Record<string, string> = { treated: `处理组（${t.target}）`, control: "对照组" };
  const start = t.post?.start.slice(5);
  const started = points.some((p) => p.day === start);
  const step = t.days > 7 ? 4 : 2;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-500">
        <span className="flex items-center gap-1.5"><i className="h-1 w-4 rounded bg-blue-600" />{names.treated}</span>
        {hasControl ? <span className="flex items-center gap-1.5"><i className="h-1 w-4 rounded bg-zinc-400" />对照组（{trend.controls.join("、")}）</span> : <span>没有可用的对照</span>}
        <span className="sm:ml-auto">{refund ? "每日退款率" : indexed ? `${t.metricName}指数（正常日均 = 100）` : `每日${t.metricName}`}</span>
      </div>
      <div role="img" aria-label="处理组与对照组走势" className="h-60">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={points} margin={{ top: 20, right: 16, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="#e4e4e7" />
            <XAxis dataKey="day" tick={TICK} tickLine={false} axisLine={{ stroke: "#e4e4e7" }} ticks={points.filter((_, i) => i % step === 0).map((p) => p.day)} interval="preserveStartEnd" />
            <YAxis tick={TICK} tickFormatter={fmt} width={44} domain={[0, "auto"]} tickLine={false} axisLine={false} />
            {started && <ReferenceArea x1={start} x2={points[points.length - 1].day} fill="#eff6ff" fillOpacity={0.8} />}
            {started && <ReferenceLine x={start} stroke="#2563eb" strokeDasharray="3 3" label={{ value: `${t.actionName}开始`, position: "top", fontSize: 12, fill: "#1d4ed8" }} />}
            <Tooltip formatter={(v, n) => [refund ? amount(Number(v), true) : fmt(Number(v)), names[String(n)]]} contentStyle={{ fontSize: 12, borderRadius: 8 }} />
            {hasControl && <Line dataKey="control" stroke="#a1a1aa" strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />}
            <Line dataKey="treated" stroke="#2563eb" strokeWidth={2.5} dot={false} connectNulls isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function Row({ g, refund, tag, strong }: { g: EffectGroup; refund: boolean; tag: string; strong?: boolean }) {
  const cell = (v: number | null, n: number | null) => <>{amount(v, refund)}{n !== null && <span className="block text-xs font-normal text-zinc-400">{n} 单</span>}</>;
  const right = "py-2 pl-2 text-right whitespace-nowrap";
  return (
    <tr className={`border-t border-zinc-100 ${strong ? "font-medium" : "text-zinc-600"}`}>
      <td className="py-2 pr-2">{g.name}<span className="block text-xs font-normal text-zinc-400">{tag}</span>{!refund && <span className="block text-xs font-normal text-zinc-400 sm:hidden">正常 {amount(g.normal, false)}</span>}</td>
      {!refund && <td className={`${right} hidden sm:table-cell`}>{amount(g.normal, false)}</td>}
      <td className={right}>{cell(g.pre, g.preOrders)}</td>
      <td className={right}>{cell(g.post, g.postOrders)}</td>
      <td className={right}>{pp(g.change, true)}</td>
    </tr>
  );
}

const brief = (s: Task["pre"]) => (s ? `${s.start.slice(5)} ~ ${s.end.slice(5)}` : "");

export function EffectResult({ t, e }: { t: Task; e: Effect }) {
  const refund = isRefund(t);
  const look = LOOK[e.verdict];
  const head = "py-2 pl-2 text-right font-medium";
  return (
    <Panel title="效果验证" extra={<span className="text-xs text-zinc-500">双重差分 · {t.metricName}</span>}>
      <AttrNotice icon={look.icon} title={`验证结论：${VERDICTS[e.verdict].name}`} tone={look.tone}>
        <p>{e.summary}</p>
        {e.net !== null && (
          <dl className="grid grid-cols-3 gap-2 tabular-nums">
            {([["处理组变化", e.treated.change], ["对照组变化", e.pooled?.change ?? null], ["净变化", e.net]] as const).map(([k, v]) => (
              <div key={k}><dt className="text-xs opacity-70">{k}</dt><dd className="text-base leading-6 font-semibold sm:text-lg"><span className="sm:hidden">{pp(v, true)}</span><span className="hidden sm:inline">{pp(v)}</span></dd></div>
            ))}
          </dl>
        )}
      </AttrNotice>
      <EffectChart t={t} trend={e.trend} />
      <div className="overflow-x-auto">
        <table aria-label="前后对比" className="w-full text-[13px] tabular-nums sm:text-sm">
          <thead className="text-xs text-zinc-500">
            <tr>
              <th className="py-2 text-left font-medium">对象</th>
              {!refund && <th className={`${head} hidden whitespace-nowrap sm:table-cell`}>正常水平</th>}
              <th className={head}>前窗口<span className="hidden font-normal whitespace-nowrap sm:block">{brief(t.pre)}</span></th>
              <th className={head}>后窗口<span className="hidden font-normal whitespace-nowrap sm:block">{brief(t.post)}</span></th>
              <th className={`${head} whitespace-nowrap`}>变化</th>
            </tr>
          </thead>
          <tbody>
            <Row g={e.treated} refund={refund} tag="处理组" strong />
            {e.pooled && <Row g={e.pooled} refund={refund} tag={`${e.controls.length} 个对象${refund ? "按订单加权" : "相加"}`} strong />}
            {e.controls.map((c) => <Row key={c.name} g={c} refund={refund} tag={`对照 · 趋势差 ${((c.gap ?? 0) * 100).toFixed(1)}pp`} />)}
          </tbody>
        </table>
      </div>
      <div aria-label="计算说明" role="group" className="space-y-1.5 rounded-lg bg-zinc-50 p-3 text-xs leading-5 text-zinc-600">
        <h3 className="text-sm font-medium text-zinc-800">计算说明</h3>
        {e.net !== null && e.pooled && <p className="font-mono text-zinc-800">净变化 = 处理组变化 − 对照组变化：{pp(e.treated.change, true)} − ({pp(e.pooled.change, true)}) = {pp(e.net, true)}</p>}
        <ul className="list-disc space-y-0.5 pl-4">{e.notes.map((n) => <li key={n}>{n}</li>)}</ul>
      </div>
    </Panel>
  );
}
