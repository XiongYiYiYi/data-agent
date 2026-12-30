/** 原型使用的账号和指标定义，口径与问数切片确认的内容一致。 */

import type { Unit } from "./format";

export const REGIONS = ["华东", "华南", "华北", "西南"] as const;
export const CHANNELS = ["App", "小程序", "网页"] as const;
export const CATEGORIES = ["家电", "服饰", "美妆", "食品", "数码"] as const;

export type Region = (typeof REGIONS)[number];
export type Dimension = "时间" | "区域" | "渠道" | "品类" | "商品";

export interface Account {
  id: string;
  name: string;
  role: "hq" | "region" | "admin";
  region?: Region;
}

export const DEMO_ACCOUNTS: Account[] = [
  { id: "hq", name: "总部运营", role: "hq" },
  { id: "east", name: "华东负责人", role: "region", region: "华东" },
  { id: "south", name: "华南负责人", role: "region", region: "华南" },
  { id: "north", name: "华北负责人", role: "region", region: "华北" },
  { id: "southwest", name: "西南负责人", role: "region", region: "西南" },
];

export const ADMIN_ACCOUNT: Account = { id: "admin", name: "管理员", role: "admin" };

export function scopeOf(account: Account): string {
  return account.region ? `仅${account.region}` : "全部区域";
}

export type MetricId =
  | "gmv"
  | "orders"
  | "units"
  | "aov"
  | "visitors"
  | "cvr"
  | "refund"
  | "refund_rate"
  | "ad_spend"
  | "roas";

export interface Metric {
  id: MetricId;
  name: string;
  unit: Unit;
  unitLabel: string;
  definition: string;
  formula: string;
  aliases: string[];
  dimensions: Dimension[];
}

const ALL: Dimension[] = ["时间", "区域", "渠道", "品类", "商品"];
const TRAFFIC: Dimension[] = ["时间", "区域", "渠道"];

export const METRICS: Metric[] = [
  { id: "gmv", name: "GMV", unit: "money", unitLabel: "元", definition: "已支付订单的实付金额，按支付日统计，不扣退款。", formula: "Σ 实付金额", aliases: ["成交额", "销售额", "交易额"], dimensions: ALL },
  { id: "orders", name: "支付订单数", unit: "count", unitLabel: "单", definition: "已支付的订单数。按商品或品类拆分时，统计包含该商品的订单。", formula: "去重计数(订单)", aliases: ["订单数", "单量"], dimensions: ALL },
  { id: "units", name: "销量", unit: "count", unitLabel: "件", definition: "已支付的商品件数。", formula: "Σ 商品件数", aliases: ["销售件数", "件数"], dimensions: ALL },
  { id: "aov", name: "客单价", unit: "money", unitLabel: "元", definition: "平均每笔支付订单的金额。", formula: "GMV ÷ 支付订单数", aliases: ["笔单价"], dimensions: ALL },
  { id: "visitors", name: "访客数", unit: "count", unitLabel: "人", definition: "每日去重访客数，跨天直接累加。", formula: "Σ 每日访客数", aliases: ["UV", "流量"], dimensions: TRAFFIC },
  { id: "cvr", name: "转化率", unit: "ratio", unitLabel: "%", definition: "支付订单数占访客数的比例。", formula: "支付订单数 ÷ 访客数", aliases: ["支付转化率"], dimensions: TRAFFIC },
  { id: "refund", name: "退款金额", unit: "money", unitLabel: "元", definition: "已完成的退款金额，按退款完成日统计。", formula: "Σ 退款金额", aliases: ["退款额"], dimensions: ALL },
  { id: "refund_rate", name: "退款率", unit: "ratio", unitLabel: "%", definition: "同期退款金额占 GMV 的比例。", formula: "退款金额 ÷ GMV", aliases: ["退货率"], dimensions: ALL },
  { id: "ad_spend", name: "广告花费", unit: "money", unitLabel: "元", definition: "广告投放的实际花费。", formula: "Σ 广告花费", aliases: ["投放花费", "广告费"], dimensions: TRAFFIC },
  { id: "roas", name: "广告投产比", unit: "multiple", unitLabel: "倍", definition: "每 1 元广告花费对应的 GMV。", formula: "GMV ÷ 广告花费", aliases: ["投产比", "ROI"], dimensions: TRAFFIC },
];

export function metricOf(id: MetricId): Metric {
  return METRICS.find((item) => item.id === id)!;
}
