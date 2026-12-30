import { Bar, BarChart, Cell, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { compact, delta, isRatio, show, waterfall, type Breakdown } from "./attribution";

const FILL = { total: "#a1a1aa", up: "#ef4444", down: "#10b981", flat: "#d4d4d8" };
const INK = { total: "#3f3f46", up: "#dc2626", down: "#059669", flat: "#71717a" };

/** 因子瀑布图：透明柱垫底，上面堆叠实际的柱。 */
export default function Waterfall({ result }: { result: Breakdown }) {
  const m = result.metric;
  const { bars, floor, top } = waterfall(result);
  const range = top - floor;
  const data = bars.map((b) => {
    const total = b.kind === "total";
    const base = total ? 0 : b.low - floor;
    return {
      ...b,
      base,
      // 给零值留一点高度，标签才有落点。
      size: Math.max(b.high - floor - base, range * 0.012),
      label: compact(b.value, m, !total),
      full: total ? show(b.value, m) : delta(b.value, m),
    };
  });

  return (
    <figure className="space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-500">
        <span className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm bg-red-500" />上升</span>
        <span className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm bg-emerald-500" />下降</span>
        <span className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm bg-zinc-400" />合计</span>
        {m === "refund_rate" && <span>退款率上升表示变差</span>}
      </div>
      <div role="img" aria-label={`因子瀑布图：${data.map((d) => `${d.name} ${d.full}`).join("，")}`} data-testid="waterfall" className="h-52 sm:h-60">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 24, right: 4, bottom: 0, left: 4 }} barCategoryGap="20%" accessibilityLayer={false}>
            <XAxis dataKey="name" interval={0} tick={{ fontSize: 12, fill: "#52525b" }} tickLine={false} axisLine={{ stroke: "#e4e4e7" }} />
            <YAxis hide domain={[0, range * 1.02]} allowDataOverflow />
            <Tooltip
              cursor={{ fill: "#f4f4f5" }}
              content={({ active, payload }) => {
                const p = payload?.[0]?.payload as (typeof data)[number] | undefined;
                if (!active || !p) return null;
                return <div className="rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs tabular-nums shadow-sm">{p.name}：{p.full}</div>;
              }}
            />
            <Bar dataKey="base" stackId="w" fill="transparent" isAnimationActive={false} maxBarSize={88} />
            <Bar dataKey="size" stackId="w" radius={3} isAnimationActive={false} maxBarSize={88}>
              {data.map((d) => <Cell key={d.name} fill={FILL[d.kind]} />)}
              <LabelList
                dataKey="label"
                content={({ x, y, width, index }) => {
                  const d = data[index ?? 0];
                  return (
                    <text x={Number(x) + Number(width) / 2} y={Number(y) - 6} textAnchor="middle" fontSize={11} fontWeight={500} fill={INK[d.kind]}>
                      {d.label}
                    </text>
                  );
                }}
              />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="text-xs leading-5 text-zinc-400">
        {isRatio(m) ? "pp 表示百分点。" : "单位：元。"}
        {floor > 0 && `纵轴从 ${compact(floor, m, false)} 起，便于看清各因子。`}
        {result.zero && `存在零值，变化全部记在${result.factors[0].name}。`}
      </figcaption>
    </figure>
  );
}
