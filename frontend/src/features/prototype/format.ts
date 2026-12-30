/** 全站统一的数字格式。 */

export type Unit = "money" | "count" | "ratio" | "multiple";

const integer = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const decimal = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function formatValue(value: number, unit: Unit): string {
  switch (unit) {
    case "money":
      return `¥${value < 1000 ? decimal.format(value) : integer.format(value)}`;
    case "count":
      return integer.format(value);
    case "ratio":
      return `${decimal.format(value * 100)}%`;
    case "multiple":
      return decimal.format(value);
  }
}

export function formatAxis(value: number, unit: Unit): string {
  if (unit === "ratio") return `${Number((value * 100).toFixed(2))}%`;
  if (unit === "multiple") return String(Number(value.toFixed(2)));
  const prefix = unit === "money" ? "¥" : "";
  if (value >= 10000) return `${prefix}${Number((value / 10000).toFixed(1))}万`;
  return `${prefix}${integer.format(value)}`;
}

/** 比率指标的变化用百分点表示，其余用相对变化。 */
export function formatChange(current: number, previous: number, unit: Unit): string {
  const diff = unit === "ratio" ? (current - previous) * 100 : ((current - previous) / previous) * 100;
  const sign = diff > 0 ? "+" : diff < 0 ? "−" : "";
  return `${sign}${Math.abs(diff).toFixed(2)}${unit === "ratio" ? " 个百分点" : "%"}`;
}

/** 涨红跌绿。 */
export function changeColor(current: number, previous: number): string {
  if (current > previous) return "text-red-600";
  if (current < previous) return "text-emerald-600";
  return "text-zinc-500";
}
