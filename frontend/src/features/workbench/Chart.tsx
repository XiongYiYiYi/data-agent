import { useState } from "react";
import { Bar, BarChart, CartesianGrid, LabelList, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { formatAxis, type ChartSpec, type TableData } from "./model";

const MAIN = "#2563eb";
const PREVIOUS = "#a1a1aa";
const TICK = { fontSize: 12, fill: "#71717a" };

const num = (v: string | number | null | undefined) => (v === null || v === undefined ? null : Number(v));

export default function Chart({ table, chart }: { table: TableData; chart: ChartSpec }) {
  const [picked, setPicked] = useState(chart.series[0]);
  const metric = chart.series.includes(picked) ? picked : chart.series[0];
  const before = `${metric}__previous`;
  const column = (key: string) => table.columns.find((c) => c.key === key);
  const unit = column(metric)?.unit ?? null;
  const compare = chart.compare && Boolean(column(before));

  let data = table.rows.map((row, i) => ({
    label: table.display[i][chart.x],
    raw: String(row[chart.x]),
    value: num(row[metric]),
    previous: num(row[before]),
    shown: table.display[i][metric],
    shownBefore: table.display[i][before],
  }));
  // 折线始终按时间先后排列。
  if (chart.type === "line") data = [...data].sort((a, b) => a.raw.localeCompare(b.raw));

  const tooltip = (
    <Tooltip
      cursor={chart.type === "bar" ? { fill: "#f4f4f5" } : { stroke: "#d4d4d8" }}
      content={({ active, payload }) => {
        const point = payload?.[0]?.payload as (typeof data)[number] | undefined;
        if (!active || !point) return null;
        return (
          <div className="rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs tabular-nums shadow-sm">
            <div className="mb-1 font-medium">{point.label}</div>
            <div className="text-blue-700">本期 {point.shown}</div>
            {compare && <div className="text-zinc-500">上期 {point.shownBefore}</div>}
          </div>
        );
      }}
    />
  );
  const axis = (v: number) => formatAxis(v, unit);
  const height = chart.type === "line" ? 220 : Math.max(140, data.length * (compare ? 44 : 34) + 30);

  return (
    <div>
      <div className="mb-2 flex min-h-5 flex-wrap items-center gap-x-4 gap-y-2 text-xs text-zinc-500">
        {chart.series.length > 1 && (
          <div className="flex flex-wrap gap-1">
            {chart.series.map((key) => (
              <button key={key} type="button" aria-pressed={key === metric} onClick={() => setPicked(key)} className="rounded-md border border-zinc-200 px-2 py-0.5 aria-pressed:border-blue-500 aria-pressed:bg-blue-50 aria-pressed:text-blue-700">
                {column(key)?.label ?? key}
              </button>
            ))}
          </div>
        )}
        <span className="flex items-center gap-1.5"><i className="h-1 w-4 rounded bg-blue-600" />本期{column(metric)?.label}</span>
        {compare && <span className="flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-zinc-400" />上期</span>}
      </div>
      <div role="img" aria-label={chart.type === "line" ? "趋势折线图" : "对比柱状图"} data-testid={`chart-${chart.type}`} style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          {chart.type === "line" ? (
            <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="#e4e4e7" />
              <XAxis dataKey="raw" tick={TICK} tickFormatter={(v: string) => v.slice(5)} minTickGap={24} tickLine={false} axisLine={{ stroke: "#e4e4e7" }} />
              <YAxis tick={TICK} tickFormatter={axis} width={52} domain={["auto", "auto"]} tickLine={false} axisLine={false} />
              {tooltip}
              {compare && <Line dataKey="previous" stroke={PREVIOUS} strokeWidth={1.5} strokeDasharray="5 4" dot={false} isAnimationActive={false} />}
              <Line dataKey="value" stroke={MAIN} strokeWidth={2.5} dot={data.length <= 10 ? { r: 3, fill: MAIN } : false} isAnimationActive={false} />
            </LineChart>
          ) : (
            <BarChart data={data} layout="vertical" margin={{ top: 0, right: 48, bottom: 0, left: 0 }} barGap={2}>
              <CartesianGrid horizontal={false} stroke="#f4f4f5" />
              <XAxis type="number" tick={TICK} tickFormatter={axis} tickCount={4} tickLine={false} axisLine={false} />
              <YAxis type="category" dataKey="label" tick={TICK} width={84} interval={0} tickLine={false} axisLine={false} tickFormatter={(v: string) => (v.length > 6 ? `${v.slice(0, 6)}…` : v)} />
              {tooltip}
              <Bar dataKey="value" fill={MAIN} radius={[0, 4, 4, 0]} maxBarSize={18} isAnimationActive={false}>
                <LabelList dataKey="value" position="right" fontSize={11} fill="#3f3f46" formatter={(v) => (v == null ? "" : axis(Number(v)))} />
              </Bar>
              {compare && <Bar dataKey="previous" fill="#d4d4d8" radius={[0, 4, 4, 0]} maxBarSize={12} isAnimationActive={false} />}
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
}
