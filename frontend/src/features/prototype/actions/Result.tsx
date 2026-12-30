import { CircleCheck, CircleHelp, CircleX } from "lucide-react";
import { CartesianGrid, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { rangeText } from "../attribution/calc";
import { Notice, Panel } from "../attribution/ui";
import { controlsOf, indexed, series, type Task } from "./model";
import { ACTIONS, amount, changeText, goalText, MAX_CONTROLS, moved, pp, sampleText, shortPp, windows, type Group, type Kind, type Verdict } from "./rules";

const TICK = { fontSize: 12, fill: "#71717a" };
const LOOK: Record<Verdict, { icon: typeof CircleCheck; tone: string }> = {
  有效: { icon: CircleCheck, tone: "border-emerald-200 bg-emerald-50 text-emerald-950" },
  无效: { icon: CircleX, tone: "border-rose-200 bg-rose-50 text-rose-950" },
  无法判断: { icon: CircleHelp, tone: "border-zinc-200 bg-zinc-100/70 text-zinc-800" },
};

export function EffectChart({ t, days }: { t: Task; days?: number }) {
  const a = ACTIONS[t.kind];
  const data = series(t, days);
  const win = windows(t.kind, t.start!);
  const fmt = (v: number) => (a.ratio ? `${(v * 100).toFixed(0)}%` : `${Math.round(v * 10) / 10}`);
  const hasControl = data[0].control !== undefined;
  const names: Record<string, string> = { treated: `处理组（${t.story.target}）`, control: "对照组", expected: "不干预的预期" };
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-500">
        <span className="flex items-center gap-1.5"><i className="h-1 w-4 rounded bg-blue-600" />{names.treated}</span>
        {hasControl && <span className="flex items-center gap-1.5"><i className="h-1 w-4 rounded bg-zinc-400" />对照组</span>}
        {hasControl && a.ratio && <span className="flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-blue-300" />不干预的预期</span>}
        <span className="ml-auto">{a.ratio ? "退款率" : !indexed(t) ? `每日${a.metric}（${a.unit}）` : `${a.metric}指数（前窗口日均 = 100）${hasControl ? "，对照组即不干预的预期" : ""}`}</span>
      </div>
      <div role="img" aria-label="处理组与对照组走势" className="h-60">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 18, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="#e4e4e7" />
            <XAxis dataKey="date" tick={TICK} tickLine={false} axisLine={{ stroke: "#e4e4e7" }} ticks={data.filter((_, i) => i % (a.days > 7 ? 4 : 2) === 0).map((p) => p.date)} interval="preserveStartEnd" />
            <YAxis tick={TICK} tickFormatter={fmt} width={44} domain={[0, "auto"]} tickLine={false} axisLine={false} />
            {data.length > a.days && <ReferenceArea x1={win.postFrom.slice(5)} x2={data[data.length - 1].date} fill="#eff6ff" fillOpacity={0.8} />}
            {data.length > a.days && <ReferenceLine x={win.postFrom.slice(5)} stroke="#2563eb" strokeDasharray="3 3" label={{ value: `${a.name}开始`, position: "top", fontSize: 12, fill: "#1d4ed8" }} />}
            <Tooltip formatter={(v, n) => [a.ratio ? `${(Number(v) * 100).toFixed(1)}%` : fmt(Number(v)), names[String(n)]]} contentStyle={{ fontSize: 12, borderRadius: 8 }} />
            {hasControl && a.ratio && <Line dataKey="expected" stroke="#93c5fd" strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false} />}
            {hasControl && <Line dataKey="control" stroke="#a1a1aa" strokeWidth={2} dot={false} isAnimationActive={false} />}
            <Line dataKey="treated" stroke="#2563eb" strokeWidth={2.5} dot={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function Row({ k, g, tag, strong }: { k: Kind; g: Group; tag: string; strong?: boolean }) {
  const cell = (v: number, n?: number) => <>{amount(k, v)}{n !== undefined && <span className="block text-xs font-normal text-zinc-400">{n} 单</span>}</>;
  return (
    <tr className={`border-t border-zinc-100 ${strong ? "font-medium" : "text-zinc-600"}`}>
      <td className="py-2 pr-2">{g.name}<span className="block text-xs font-normal text-zinc-400">{tag}</span></td>
      <td className="py-2 pl-2 text-right whitespace-nowrap">{cell(g.pre, g.preOrders)}</td>
      <td className="py-2 pl-2 text-right whitespace-nowrap">{cell(g.post, g.postOrders)}</td>
      <td className="py-2 pl-2 text-right whitespace-nowrap">{changeText(k, moved(k, g))}</td>
    </tr>
  );
}

export function Result({ t }: { t: Task }) {
  const o = t.outcome!;
  const a = ACTIONS[t.kind];
  const plan = t.story.plan!;
  const win = windows(t.kind, t.start!);
  const controls = controlsOf(t);
  const look = LOOK[o.verdict];
  const how = a.ratio ? "后窗口 − 前窗口" : "后窗口 ÷ 前窗口 − 1";
  return (
    <Panel title="效果验证" extra={<span className="text-xs text-zinc-500">双重差分 · {a.metric}</span>}>
      <Notice icon={look.icon} title={`验证结论：${o.verdict}`} tone={look.tone}>
        <p>{o.reason}</p>
        {o.net !== null && (
          <dl className="grid grid-cols-3 gap-2 tabular-nums">
            {[["处理组变化", changeText(t.kind, o.treated)], ["对照组变化", changeText(t.kind, o.control)], ["净变化", pp(o.net)]].map(([k, v]) => (
              <div key={k}><dt className="text-xs opacity-70">{k}</dt><dd className="text-base leading-6 font-semibold sm:text-lg">{v}</dd></div>
            ))}
          </dl>
        )}
      </Notice>
      <EffectChart t={t} />
      <table aria-label="前后对比" className="w-full text-sm tabular-nums">
        <thead className="text-xs text-zinc-500">
          <tr>
            <th className="py-2 text-left font-medium">对象</th>
            <th className="py-2 pl-2 text-right font-medium">前窗口<span className="block font-normal whitespace-nowrap">{win.preFrom.slice(5)} ~ {win.preTo.slice(5)}</span></th>
            <th className="py-2 pl-2 text-right font-medium">后窗口<span className="block font-normal whitespace-nowrap">{win.postFrom.slice(5)} ~ {win.postTo.slice(5)}</span></th>
            <th className="py-2 pl-2 text-right font-medium">变化</th>
          </tr>
        </thead>
        <tbody>
          <Row k={t.kind} g={plan.treated} tag="处理组" strong />
          {o.pooled && <Row k={t.kind} g={o.pooled} tag={`${controls.length} 个对象${a.ratio ? "按订单加权" : "相加"}`} strong />}
          {controls.map((c) => <Row key={c.name} k={t.kind} g={c} tag={`对照 · 趋势差 ${((c.gap ?? 0) * 100).toFixed(0)}pp`} />)}
        </tbody>
      </table>
      <div aria-label="计算说明" role="group" className="space-y-1.5 rounded-lg bg-zinc-50 p-3 text-xs leading-5 text-zinc-600">
        <h3 className="text-sm font-medium text-zinc-800">计算说明</h3>
        <p className="font-mono text-zinc-800">净变化 = 处理组变化 − 对照组变化{o.net !== null && `：${changeText(t.kind, o.treated)} − (${changeText(t.kind, o.control)}) = ${shortPp(o.net)}`}</p>
        <ul className="list-disc space-y-0.5 pl-4">
          <li>各组变化 = {how}。减去对照组的变化，是为了扣掉不干预也会发生的自然波动。</li>
          <li>前后窗口各 {a.days} 天：{rangeText(win.preFrom, win.preTo)} 对比 {rangeText(win.postFrom, win.postTo)}。</li>
          <li>对照组取{t.story.region}的{t.story.family === "渠道" ? "其他渠道" : `${t.story.family}类商品`}中未被干预、异常前 4 周趋势最接近的对象，至多 {MAX_CONTROLS} 个。</li>
          <li>{goalText(t.kind)}判为有效，否则无效。要求{sampleText(t.kind)}；没有对照{a.ratio ? "或样本不足" : "、样本不足或前窗口为 0"}时为无法判断。</li>
        </ul>
      </div>
    </Panel>
  );
}
