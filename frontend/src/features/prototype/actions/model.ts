/** 行动闭环原型的假数据和状态流转。 */

import { baselineOf, count, lmdi, money, pct, type AttrMetric, type Cause } from "../attribution/calc";
import type { Analysis, Breakdown, Evidence, Tool } from "../attribution/data";
import { scopeOf, type Account, type Region } from "../catalog";
import { ACTIONS, between, judge, kindOf, MAX_CONTROLS, shift, START, stepError, tooLate, windows, type Group, type Kind, type Outcome } from "./rules";

export interface Story {
  id: string;
  region: Region;
  target: string;
  /** 同类对象的范围，用来挑选对照。 */
  family: string;
  cause: Cause;
  metric: AttrMetric;
  from: string;
  to: string;
  /** 归因的基期值和本期值。 */
  base: number;
  now: number;
  impact: number;
  evidence: string;
  /** 以下为模拟器的隐藏参数，页面不直接展示。 */
  plan?: { action: string; treated: Group; controls: Group[]; delay?: number };
  retry?: Story;
}

const week = (to: string) => ({ from: shift(to, -6), to });
const NOW = week("2026-12-29");
const g = (name: string, pre: number, post: number, gap?: number): Group => ({ name, pre, post, gap });
const r = (name: string, pre: number, post: number, preOrders: number, postOrders: number, gap?: number): Group => ({ name, pre, post, preOrders, postOrders, gap });

function restock(id: string, region: Region, target: string, family: string, price: number, pre: number, post: number, controls: Group[], to = NOW.to, delay?: number): Story {
  const normal = Math.max(post, Math.round(pre * 3));
  return {
    id, region, target, family, cause: "缺货", metric: "gmv", ...week(to), base: normal * price, now: pre * price, impact: (normal - pre) * price,
    evidence: `本期 7 天中有 ${pre ? 5 : 7} 天日终库存为 0，销量下降 ${pct(1 - pre / normal, 0)}。`,
    plan: { action: `为${region}仓的${target}补货 ${count(normal * 4)} 件`, treated: g(target, pre, post), controls, delay },
  };
}
function budget(id: string, region: Region, target: string, daily: number, pre: number, post: number, controls: Group[], to = NOW.to, delay?: number): Story {
  const normal = Math.round(pre / 0.6);
  return {
    id, region, target, family: "渠道", cause: "投放削减", metric: "gmv", ...week(to), base: normal * 12, now: pre * 12, impact: (normal - pre) * 12,
    evidence: `日预算从 ${money(daily)} 降到 ${money(daily * 0.5)}，该渠道访客数下降 40%。`,
    plan: { action: `把${region} ${target} 的日预算从 ${money(daily * 0.5)} 恢复到 ${money(daily)}`, treated: g(target, pre, post), controls, delay },
  };
}
function quality(id: string, region: Region, target: string, family: string, price: number, treated: Group, controls: Group[], to = NOW.to, delay?: number): Story {
  return {
    id, region, target, family, cause: "商品质量问题", metric: "refund_rate", ...week(to), base: 0.05, now: treated.pre, impact: Math.round((treated.pre - 0.05) * (treated.preOrders ?? 0) * price / 2),
    evidence: `本期收到 14 条质量反馈，基期为 2 条，该商品退款率从 5% 升至 ${pct(treated.pre, 0)}。`,
    plan: { action: `排查${target}近期批次的质量问题`, treated, controls, delay },
  };
}

const CURRENT: Story[] = [
  restock("south-fryer", "华南", "空气炸锅", "家电", 399, 20, 80, [g("电饭煲", 40, 45, 0.03), g("破壁机", 35, 38, 0.05), g("电热水壶", 25, 27, 0.08)]),
  budget("southwest-app", "西南", "App", 6000, 9000, 13800, [g("小程序", 8000, 8400, 0.04), g("网页", 4000, 4100, 0.07)], NOW.to, 3),
  quality("east-coat", "华东", "羊毛大衣", "服饰", 699, r("羊毛大衣", 0.28, 0.09, 320, 360), [r("羽绒服", 0.08, 0.07, 300, 300, 0.02), r("针织衫", 0.06, 0.05, 300, 300, 0.04), r("风衣", 0.07, 0.06, 200, 200, 0.06)]),
  { id: "north-mini", region: "华北", target: "小程序", family: "渠道", cause: "活动变化", metric: "gmv", ...NOW, base: 160000, now: 112000, impact: 48000, evidence: "“小程序满减周”在本期开始前结束，本期没有接续活动。" },
  { id: "east-shoe", region: "华东", target: "运动鞋", family: "服饰", cause: "原因未确认", metric: "gmv", ...NOW, base: 52000, now: 31000, impact: 21000, evidence: "库存充足，预算没有调整，质量反馈与基期持平。" },
];

/** 推进时间后巡检发现的新异常。 */
const LATER: Story[] = [
  restock("later-1", "华北", "降噪耳机", "数码", 599, 30, 96, [g("蓝牙音箱", 60, 63, 0.04), g("摄像头", 50, 51, 0.06)]),
  quality("later-2", "华南", "保湿精华", "美妆", 259, r("保湿精华", 0.22, 0.19, 240, 250), [r("防晒霜", 0.05, 0.05, 200, 210, 0.03), r("洁面乳", 0.04, 0.04, 260, 250, 0.05)]),
  budget("later-3", "华北", "网页", 4000, 5000, 8200, [g("App", 12000, 12300, 0.05), g("小程序", 7000, 7100, 0.06)]),
  restock("later-4", "西南", "坚果礼盒", "食品", 109, 120, 300, [g("咖啡豆", 200, 210, 0.04), g("茶叶礼盒", 150, 160, 0.07)]),
];

export const STATUSES = ["待确认", "执行中", "待验证", "已出结果", "已存档", "已驳回"] as const;
export type Status = (typeof STATUSES)[number];
export interface Entry { status: Status | "重新分析"; date: string; who: string; note: string }

export interface Task {
  id: string;
  story: Story;
  kind: Kind;
  status: Status;
  version: number;
  source: "异常详情" | "归因卡片" | "重新分析";
  start?: string;
  outcome?: Outcome;
  log: Entry[];
  /** 重新分析的结果。 */
  retry?: Story;
  parent?: string;
  review?: string;
}

export interface Advance { key: string; from: string; to: string; days: number; started: string[]; done: string[]; found?: string }
export interface World { today: string; events: Story[]; tasks: Task[]; advances: Advance[]; patrol: string }

export const titleOf = (t: { kind: Kind; story: Story }) => `${ACTIONS[t.kind].name} · ${t.story.region} ${t.story.target}`;
export const visible = (a: Account, region: Region) => !a.region || a.region === region;
export const used = (w: World) => between(START, w.today);
export const sameSlot = (a: Story, b: Story) => a.region === b.region && a.target === b.target && a.from === b.from && a.to === b.to;
export const taskFor = (w: World, s: Story) => w.tasks.find((t) => sameSlot(t.story, s));
export const observed = (w: World, t: Task) => (t.start ? Math.min(ACTIONS[t.kind].days, between(t.start, w.today)) : 0);

const SYSTEM = "系统";

function settle(t: Task, today: string): Task {
  if (!t.start || (t.status !== "执行中" && t.status !== "待验证")) return t;
  const win = windows(t.kind, t.start);
  let next = t;
  if (today > t.start && t.status === "执行中") {
    next = { ...next, status: "待验证", version: next.version + 1, log: [...next.log, { status: "待验证", date: today, who: SYSTEM, note: today >= win.due ? "已收到干预后的完整数据" : `已收到干预后的数据，开始观察，预计 ${win.due} 出结果` }] };
  }
  if (today >= win.due) {
    const plan = t.story.plan!;
    const outcome = judge(t.kind, plan.treated, plan.controls);
    next = { ...next, status: "已出结果", outcome, version: next.version + 1, log: [...next.log, { status: "已出结果", date: today, who: SYSTEM, note: `自动验证：${outcome.verdict}` }] };
  }
  return next;
}

function make(id: string, story: Story, date: string, who: string, source: Task["source"], parent?: string): Task {
  return { id, story, kind: kindOf(story.cause)!, status: "待确认", version: 1, source, parent, log: [{ status: "待确认", date, who, note: `从${source}创建，按原因“${story.cause}”匹配动作` }] };
}
const confirm = (t: Task, date: string, who: string): Task => ({ ...t, status: "执行中", start: date, version: t.version + 1, log: [...t.log, { status: "执行中", date, who, note: "确认执行，写入干预事件" }] });
const reject = (t: Task, date: string, who: string, why: string): Task => ({ ...t, status: "已驳回", version: t.version + 1, log: [...t.log, { status: "已驳回", date, who, note: why || "未填写理由" }] });
const archive = (t: Task, date: string, who: string, review: string): Task => ({ ...t, status: "已存档", review, version: t.version + 1, log: [...t.log, { status: "已存档", date, who, note: review }] });

function past(id: string, s: Story, who: string, source: Task["source"] = "异常详情") {
  const d = shift(s.to, 1);
  const t = confirm(make(id, s, d, who, source), d, who);
  const due = windows(t.kind, d).due;
  return settle(settle(t, shift(d, 1)), due < START ? due : START);
}

export function initialWorld(): World {
  const failed = restock("h2", "华北", "机械键盘", "数码", 459, 40, 58, [g("无线鼠标", 80, 108, 0.04), g("显示器支架", 60, 80, 0.06), g("扩展坞", 60, 82, 0.09)], "2026-12-19");
  failed.retry = quality("h2-retry", "华北", "机械键盘", "数码", 459, r("机械键盘", 0.24, 0.08, 120, 150), [r("无线鼠标", 0.06, 0.06, 200, 210, 0.03), r("扩展坞", 0.05, 0.05, 150, 150, 0.05)], "2026-12-26");
  const small = restock("h3", "西南", "扫地机器人", "家电", 2399, 3, 14, [g("吸尘器", 30, 31, 0.05), g("除螨仪", 20, 21, 0.08)], "2026-12-17");
  const old = quality("h6", "华东", "跑鞋", "服饰", 459, r("跑鞋", 0.25, 0.08, 200, 240), [r("帆布鞋", 0.07, 0.07, 200, 200, 0.03), r("短靴", 0.09, 0.08, 150, 160, 0.05)], "2026-12-05");
  const running = quality("h4", "华东", "电动牙刷", "家电", 299, r("电动牙刷", 0.26, 0.1, 260, 300), [r("剃须刀", 0.06, 0.06, 200, 200, 0.03), r("吹风机", 0.05, 0.05, 180, 190, 0.05)], "2026-12-20", 4);
  const waiting = budget("h5", "华南", "小程序", 5000, 7000, 10800, [g("App", 14000, 14300, 0.04), g("网页", 5000, 5100, 0.07)], "2026-12-28");
  return {
    today: START,
    events: CURRENT,
    advances: [],
    patrol: "服务启动时自动运行",
    tasks: [
      make("T-108", CURRENT[1], START, "西南负责人", "异常详情"),
      confirm(make("T-107", waiting, START, "华南负责人", "归因卡片"), START, "华南负责人"),
      past("T-106", running, "华东负责人"),
      past("T-105", budget("h1", "华东", "App", 9000, 12000, 20400, [g("小程序", 15000, 15900, 0.03), g("网页", 5000, 5300, 0.06)], "2026-12-21"), "总部运营"),
      past("T-104", failed, "华北负责人"),
      past("T-103", small, "西南负责人", "归因卡片"),
      archive(past("T-102", old, "华东负责人"), "2026-12-21", "管理员", "排查后更换了鞋底供应商，退款率回到正常水平，经验可复用。"),
      reject(make("T-101", restock("h7", "华南", "保温杯", "家居", 129, 90, 260, [], "2026-12-02"), "2026-12-03", "华南负责人", "异常详情"), "2026-12-03", "华南负责人", "该款下月停售，不再补货。"),
      past("T-100", restock("h8", "华南", "除湿机", "家电", 1299, 0, 40, [g("加湿器", 60, 62, 0.04), g("净化器", 40, 41, 0.07)], "2026-11-24"), "华南负责人"),
    ],
  };
}

export type Op =
  | { type: "create"; story: Story; source: Task["source"]; parent?: string }
  | { type: "confirm" | "retry"; id: string; version: number }
  | { type: "reject" | "archive"; id: string; version: number; note: string }
  | { type: "advance"; days: number; key: string };

export const nextId = (w: World) => `T-${100 + w.tasks.length}`;
export const canRetry = (t: Task) => t.outcome?.verdict === "无效" && !t.retry && !t.parent;

function retryOf(t: Task): Story {
  const win = windows(t.kind, t.start!);
  return t.story.retry ?? {
    ...t.story, id: `${t.story.id}-retry`, cause: "原因未确认", from: win.postFrom, to: win.postTo, plan: undefined, retry: undefined,
    evidence: `已排除“${t.story.cause}”，其余证据都不满足最低条件。`,
  };
}

/** 所有操作都校验身份和版本，重复提交不会产生第二次变更。 */
export function apply(w: World, who: Account, op: Op): World {
  if (op.type === "advance") {
    if (who.role !== "admin" || w.advances.some((a) => a.key === op.key) || stepError(op.days, used(w))) return w;
    const to = shift(w.today, op.days);
    const tasks = w.tasks.map((t) => settle(t, to));
    const changed = (s: Status) => tasks.filter((t, i) => t.log.slice(w.tasks[i].log.length).some((e) => e.status === s)).map((t) => t.id);
    // 每个模板只出现一次，避免同一对象反复出现。
    const seed = LATER[w.advances.length];
    const found = seed && { ...seed, ...week(shift(to, -1)) };
    return { today: to, tasks, events: found ? [found, ...w.events] : w.events, patrol: "推进时间后自动运行", advances: [{ key: op.key, from: w.today, to, days: op.days, started: changed("待验证"), done: changed("已出结果"), found: found?.id }, ...w.advances] };
  }
  if (op.type === "create") {
    if (!visible(who, op.story.region) || !kindOf(op.story.cause) || taskFor(w, op.story)) return w;
    return { ...w, tasks: [make(nextId(w), op.story, w.today, who.name, op.source, op.parent), ...w.tasks] };
  }
  const t = w.tasks.find((x) => x.id === op.id);
  if (!t || t.version !== op.version || !visible(who, t.story.region)) return w;
  let next = t;
  if (op.type === "confirm" && t.status === "待确认" && !tooLate(t.kind, w.today)) next = confirm(t, w.today, who.name);
  if (op.type === "reject" && t.status === "待确认") next = reject(t, w.today, who.name, op.note.trim());
  if (op.type === "archive" && t.status === "已出结果" && who.role === "admin" && op.note.trim()) next = archive(t, w.today, who.name, op.note.trim());
  if (op.type === "retry" && canRetry(t)) {
    const retry = retryOf(t);
    next = { ...t, retry, version: t.version + 1, log: [...t.log, { status: "重新分析", date: w.today, who: who.name, note: `排除“${t.story.cause}”后重新分析：${retry.cause}` }] };
  }
  return next === t ? w : { ...w, tasks: w.tasks.map((x) => (x.id === t.id ? next : x)) };
}

// ---------- 走势 ----------

export interface Point { date: string; treated: number; control?: number; expected?: number }
const NOISE = [0.04, -0.05, 0.02, 0.06, -0.03, -0.06, 0.02];

/** 把窗口合计摊到每一天，合计与窗口值一致。计数类换算成指数（前窗口日均 = 100）。 */
/** 计数类用指数对比；前窗口为 0 时改用日均件数。 */
export const indexed = (t: Task) => !ACTIONS[t.kind].ratio && t.story.plan!.treated.pre > 0;

export function series(t: Task, days = ACTIONS[t.kind].days): Point[] {
  const a = ACTIONS[t.kind];
  const plan = t.story.plan!;
  const n = a.days;
  const o = judge(t.kind, plan.treated, plan.controls);
  const win = windows(t.kind, t.start!);
  const spread = (g: Group, offset: number, delay = 0) => {
    const level = (v: number) => (a.ratio ? v : indexed(t) ? (v / g.pre) * 100 : v / n);
    const [x, y] = [level(g.pre), level(g.post)];
    const wave = (i: number) => NOISE[(i + offset) % 7];
    const pre = Array.from({ length: n }, (_, i) => x * (1 + wave(i)));
    const raw = Array.from({ length: n }, (_, i) => (i < delay ? x : y) * (1 + wave(i)));
    // 保持后窗口均值不变。
    const fix = y - raw.reduce((s, v) => s + v, 0) / n;
    const late = n - delay;
    return [...pre, ...raw.map((v, i) => (i < delay ? v : v + (fix * n) / late))];
  };
  const treated = spread(plan.treated, 0, plan.delay);
  const control = o.pooled ? spread(o.pooled, 3) : undefined;
  const expected = o.pooled && a.ratio ? plan.treated.pre + (o.control ?? 0) : undefined;
  return treated.slice(0, n + days).map((v, i) => ({ date: shift(win.preFrom, i).slice(5), treated: v, control: control?.[i], expected: i >= n ? expected : undefined }));
}

// ---------- 归因卡片 ----------

const TOOL: Partial<Record<Cause, Tool>> = { 缺货: "库存", 投放削减: "预算", 商品质量问题: "质量反馈", 活动变化: "活动" };
const CHANNELS = ["App", "小程序", "网页"];

export const eventTitle = (s: Story) => `${s.region} ${s.target} ${s.metric === "refund_rate" ? "退款率上升" : "GMV 下降"}`;

function breakdown(s: Story): Breakdown {
  const diff = s.now - s.base;
  if (s.metric === "refund_rate") {
    return { before: s.base, after: s.now, zero: false, method: "中点权重法", factors: [{ name: "结构变化", value: 0, before: "", after: "" }, { name: "比率变化", value: diff, before: "", after: "" }], dims: [] };
  }
  const channel = CHANNELS.includes(s.target);
  const u = s.plan?.treated.pre ?? Math.round(s.now / 400);
  const price = s.now / u;
  const f0 = channel ? [s.base / 12, 0.04, 300] : [s.base / price, price];
  const f1 = channel ? [(s.now / 12) * (s.cause === "投放削减" ? 1 : 1.25), s.cause === "投放削减" ? 0.04 : 0.032, 300] : [u, price];
  const { parts } = lmdi(f0, f1);
  const names = channel ? ["访客数", "转化率", "客单价"] : ["销量", "单价"];
  const fmt = (v: number, i: number) => (i === 0 ? count(v) : channel && i === 1 ? pct(v, 2) : money(v));
  return { before: s.base, after: s.now, zero: false, method: "LMDI", factors: names.map((name, i) => ({ name, value: parts[i], before: fmt(f0[i], i), after: fmt(f1[i], i) })), dims: [] };
}

export function analysisOf(s: Story, account: Account): Analysis {
  const channel = CHANNELS.includes(s.target);
  const tool = TOOL[s.cause];
  const where = `${s.region} ${s.target}`;
  const ev = (id: string, t: Tool, text: string, supports: boolean): Evidence => ({ id, tool: t, target: where, text, supports, table: "", facts: [] });
  const evidence = tool
    ? [ev("E1", tool, s.evidence, true), tool === "活动" ? ev("E2", "库存", "库存充足，没有出现断货。", false) : ev("E2", "活动", "基期和本期都没有相关活动。", false)]
    : [ev("E1", "库存", s.evidence, false)];
  const head = s.metric === "refund_rate" ? `${where}的退款率为 ${pct(s.now)}，较基期上升 ${((s.now - s.base) * 100).toFixed(1)} 个百分点。` : `${where}的 GMV 为 ${money(s.now)}，较基期下降 ${pct(1 - s.now / s.base)}。`;
  return {
    query: { metric: s.metric, start: s.from, end: s.to, region: s.region, ...(channel ? { channel: s.target as "App" } : { product: s.target }) },
    question: `${where} ${s.to === NOW.to ? "近 7 天" : `${s.from} 至 ${s.to}`}的${s.metric === "refund_rate" ? "退款率为什么上升" : " GMV 为什么下降"}？`,
    status: tool ? "ok" : "unknown",
    baseline: { ...baselineOf(s.from, s.to), excluded: [], samples: [] },
    filters: `区域：${s.region}；${channel ? "渠道" : "商品"}：${s.target}`,
    permission: scopeOf(account),
    result: breakdown(s),
    cause: s.cause,
    conclusion: head + (tool ? s.evidence : "已核查的证据都无法解释这次变化。"),
    evidence,
    hypotheses: tool ? [{ cause: s.cause, guess: `${s.target}可能存在${s.cause}`, status: "成立", refs: ["E1"] }] : [],
    steps: [{ name: "计算基期", ms: 300, ok: true }, { name: "拆解变化", ms: 400, ok: true }, { name: "取证与推断", ms: 2600, ok: true }, { name: "复核推理", note: "通过", ms: 1200, ok: true }],
  };
}

export const controlsOf = (t: Task) => t.story.plan!.controls.slice(0, MAX_CONTROLS);
