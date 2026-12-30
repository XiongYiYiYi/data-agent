import { useEffect, useRef, useState } from "react";

import { changeColor, formatAxis, formatChange, formatValue, type Unit } from "./format";
import type { Point } from "./mock";

const H = 190;
const PAD = { left: 60, right: 22, top: 12, bottom: 28 };

export function TrendChart({ points, unit }: { points: Point[]; unit: Unit }) {
  const [active, setActive] = useState<number | null>(null);
  const [W, setW] = useState(640);
  const box = useRef<HTMLDivElement>(null);
  // 按实际宽度绘制，手机上文字不会被缩小。
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setW(Math.max(240, entry.contentRect.width)));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);
  const values = points.flatMap((p) => [p.value, p.previous]);
  const min = Math.min(...values);
  const max = Math.max(...values);
  // 取整洁的刻度间隔。
  const raw = (max - min) / 4 || 1;
  const base = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * base).find((s) => s >= raw)!;
  const lo = Math.floor(min / step) * step;
  const ticks = Math.ceil((max - lo) / step) || 1;
  const hi = lo + ticks * step;
  const innerW = W - PAD.left - PAD.right;
  const innerH = H - PAD.top - PAD.bottom;
  const x = (i: number) => PAD.left + (innerW * i) / (points.length - 1);
  const y = (v: number) => PAD.top + innerH * (1 - (v - lo) / (hi - lo));
  const path = (key: "value" | "previous") =>
    points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[key]).toFixed(1)}`).join(" ");
  const every = Math.ceil(points.length / Math.max(3, Math.floor(innerW / 60)));
  const shown = active === null ? null : points[active];

  return (
    <div ref={box}>
      <div className="mb-2 flex min-h-5 flex-wrap items-center gap-x-4 gap-y-1 text-xs text-zinc-500">
        <span className="flex items-center gap-1.5"><i className="h-0.5 w-4 bg-blue-600" />本期</span>
        <span className="flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-zinc-400" />上期</span>
        {shown && (
          <span className="ml-auto tabular-nums text-zinc-700">
            {shown.label}：{formatValue(shown.value, unit)}（上期 {formatValue(shown.previous, unit)}）
          </span>
        )}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} height={H} className="block w-full" role="img" aria-label="趋势折线图" onMouseLeave={() => setActive(null)}>
        {Array.from({ length: ticks + 1 }, (_, i) => {
          const v = lo + step * i;
          return (
            <g key={i}>
              <line x1={PAD.left} x2={W - PAD.right} y1={y(v)} y2={y(v)} stroke="#e4e4e7" />
              <text x={PAD.left - 8} y={y(v) + 4} textAnchor="end" fontSize="12" fill="#71717a">{formatAxis(v, unit)}</text>
            </g>
          );
        })}
        <path d={path("previous")} fill="none" stroke="#a1a1aa" strokeWidth="1.5" strokeDasharray="5 4" />
        <path d={path("value")} fill="none" stroke="#2563eb" strokeWidth="2.5" strokeLinejoin="round" />
        {points.map((p, i) => (
          <g key={p.label} onMouseEnter={() => setActive(i)} onClick={() => setActive(i)}>
            <rect x={x(i) - innerW / points.length / 2} y={0} width={innerW / points.length} height={H} fill="transparent" />
            {(points.length <= 10 || active === i) && <circle cx={x(i)} cy={y(p.value)} r={active === i ? 5 : 3} fill="#2563eb" />}
            {i % every === 0 && <text x={x(i)} y={H - 6} textAnchor="middle" fontSize="12" fill="#71717a">{p.label}</text>}
          </g>
        ))}
      </svg>
    </div>
  );
}

export function CompareChart({ points, unit }: { points: Point[]; unit: Unit }) {
  const max = Math.max(...points.map((p) => p.value));
  return (
    <ul className="space-y-3" aria-label="对比柱状图">
      {points.map((p) => (
        <li key={p.label} className="grid grid-cols-[4.5rem_1fr] items-center gap-x-3 gap-y-1 text-sm sm:grid-cols-[5rem_1fr_auto]">
          <span className="truncate text-zinc-700">{p.label}</span>
          <div className="h-5 rounded bg-zinc-100">
            <div className="h-5 rounded bg-blue-600" style={{ width: `${(p.value / max) * 100}%` }} />
          </div>
          <div className="col-start-2 flex gap-3 tabular-nums sm:col-start-3 sm:w-56 sm:justify-end">
            <span className="text-zinc-900">{formatValue(p.value, unit)}</span>
            <span className={`min-w-24 text-right text-xs leading-5 ${changeColor(p.value, p.previous)}`}>
              {formatChange(p.value, p.previous, unit)}
            </span>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function ResultTable({ points, unit, dimension }: { points: Point[]; unit: Unit; dimension: string }) {
  return (
    <div className="max-h-72 overflow-auto rounded-lg border border-zinc-200">
      <table className="w-full text-sm tabular-nums">
        <thead className="sticky top-0 bg-zinc-50 text-xs text-zinc-500">
          <tr>
            <th className="px-3 py-2 text-left font-medium">{dimension}</th>
            <th className="px-3 py-2 text-right font-medium">本期</th>
            <th className="px-3 py-2 text-right font-medium">上期</th>
            <th className="px-3 py-2 text-right font-medium">变化</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.label} className="border-t border-zinc-100">
              <td className="px-3 py-2 whitespace-nowrap">{p.label}</td>
              <td className="px-3 py-2 text-right">{formatValue(p.value, unit)}</td>
              <td className="px-3 py-2 text-right text-zinc-500">{formatValue(p.previous, unit)}</td>
              <td className={`px-3 py-2 text-right whitespace-nowrap ${changeColor(p.value, p.previous)}`}>
                {formatChange(p.value, p.previous, unit)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
