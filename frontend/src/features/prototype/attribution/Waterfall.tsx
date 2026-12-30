import { clean, compact, delta, isRatio, show, tone, type AttrMetric } from "./calc";
import type { Breakdown } from "./data";

interface Bar { name: string; low: number; high: number; end: number; value: number; kind: "total" | "up" | "down" | "flat" }

const FILL = { total: "bg-zinc-400", up: "bg-red-500", down: "bg-emerald-500", flat: "bg-zinc-300" };

/** 因子瀑布图：基期 → 各因子贡献 → 本期，涨红跌绿。 */
export function Waterfall({ result, metric }: { result: Breakdown; metric: AttrMetric }) {
  const bars: Bar[] = [{ name: "基期", low: 0, high: result.before, end: result.before, value: result.before, kind: "total" }];
  let level = result.before;
  for (const f of result.factors) {
    const next = level + f.value;
    const v = clean(f.value, metric);
    bars.push({ name: f.name, low: Math.min(level, next), high: Math.max(level, next), end: next, value: f.value, kind: v > 0 ? "up" : v < 0 ? "down" : "flat" });
    level = next;
  }
  bars.push({ name: "本期", low: 0, high: result.after, end: result.after, value: result.after, kind: "total" });

  const top = Math.max(...bars.map((b) => b.high));
  const bottom = Math.min(...bars.map((b) => b.end));
  const swing = top - bottom || top * 0.1 || 1;
  // 变化相对总量很小时截断纵轴，否则因子柱看不清。
  const floor = swing < top * 0.4 ? Math.max(0, bottom - swing * 0.8) : 0;
  const y = (v: number) => ((Math.max(v, floor) - floor) / ((top - floor) || 1)) * 100;

  return (
    <figure className="space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-500">
        <span className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm bg-red-500" />上升</span>
        <span className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm bg-emerald-500" />下降</span>
        <span className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm bg-zinc-400" />合计</span>
        {metric === "refund_rate" && <span>退款率上升表示变差</span>}
      </div>
      <ol aria-label="因子瀑布图" className="flex pt-6">
        {bars.map((b, i) => {
          const total = b.kind === "total";
          const full = total ? show(b.value, metric) : delta(b.value, metric);
          return (
            <li key={b.name} data-kind={b.kind} title={`${b.name}：${full}`} aria-label={`${b.name}：${full}`} className="min-w-0 flex-1">
              <div className="relative h-36 border-b border-zinc-200 sm:h-44">
                {i < bars.length - 1 && <div className="absolute right-[-50%] left-1/2 border-t border-dashed border-zinc-300" style={{ bottom: `${y(b.end)}%` }} />}
                <div className={`absolute inset-x-[22%] rounded-[3px] ${FILL[b.kind]}`} style={{ bottom: `${y(b.low)}%`, height: `max(2px, ${y(b.high) - y(b.low)}%)` }} />
                <span className={`absolute inset-x-0 mb-1 text-center text-[11px] font-medium whitespace-nowrap tabular-nums sm:text-xs ${total ? "text-zinc-700" : tone(b.value, metric)}`} style={{ bottom: `${y(b.high)}%` }}>
                  {compact(b.value, metric, !total)}
                </span>
              </div>
              <div className="pt-1.5 text-center text-xs whitespace-nowrap text-zinc-600">{b.name}</div>
            </li>
          );
        })}
      </ol>
      <figcaption className="text-xs leading-5 text-zinc-400">
        {isRatio(metric) ? "pp 表示百分点。" : "单位：元。"}
        {floor > 0 && `纵轴从 ${compact(floor, metric, false)} 起，便于看清各因子。`}
        {result.zero && `存在零值，变化全部记在${result.factors[0].name}。`}
      </figcaption>
    </figure>
  );
}
