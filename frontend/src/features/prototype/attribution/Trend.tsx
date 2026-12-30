import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

const TICK = { fontSize: 12, fill: "#71717a" };

export interface TrendPoint { label: string; ours: number; base: number }

export default function Trend({ data, format, percent }: { data: TrendPoint[]; format: (v: number) => string; percent: boolean }) {
  return (
    <div role="img" aria-label="历次评测趋势图" className="h-52">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          <CartesianGrid vertical={false} stroke="#e4e4e7" />
          <XAxis dataKey="label" tick={TICK} tickLine={false} axisLine={{ stroke: "#e4e4e7" }} padding={{ left: 12, right: 12 }} />
          <YAxis tick={TICK} tickFormatter={format} width={48} domain={percent ? [0.4, 1] : [0, "auto"]} ticks={percent ? [0.4, 0.6, 0.8, 1] : undefined} tickLine={false} axisLine={false} />
          <Tooltip
            content={({ active, payload }) => {
              const p = payload?.[0]?.payload as TrendPoint | undefined;
              if (!active || !p) return null;
              return (
                <div className="rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs tabular-nums shadow-sm">
                  <div className="mb-1 font-medium">{p.label}</div>
                  <div className="text-blue-700">本系统 {format(p.ours)}</div>
                  <div className="text-zinc-500">基线 {format(p.base)}</div>
                </div>
              );
            }}
          />
          <Line dataKey="base" stroke="#a1a1aa" strokeWidth={1.5} strokeDasharray="5 4" dot={false} isAnimationActive={false} />
          <Line dataKey="ours" stroke="#2563eb" strokeWidth={2.5} dot={{ r: 3, fill: "#2563eb" }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
