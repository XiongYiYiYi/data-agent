import type { StoredContentBlock, ThreadSnapshot, TurnRun, TurnStep } from "../../api/generated";
import type { Attribution } from "./attribution";

export type Unit = "money" | "count" | "ratio" | "multiple" | "change";
export type Rating = "up" | "down";

export interface Column {
  key: string;
  label: string;
  unit: Unit | null;
}

export interface ChartSpec {
  type: "line" | "bar";
  title: string;
  x: string;
  series: string[];
  compare: boolean;
}

export interface TableData {
  runId?: string;
  queryId?: string;
  columns: Column[];
  rows: Record<string, string | number | null>[];
  display: Record<string, string>[];
  truncated: boolean;
  chart?: ChartSpec | null;
}

interface Period {
  start: string;
  end: string;
}

export interface Basis {
  metrics: { key: string; name: string; description: string; formula: string }[];
  period: Period;
  previousPeriod: Period | null;
  filters: { dimension: string; name: string; values: string[] }[];
  scope: string;
  dataAsOf: string;
  /** 归因使用的基期。 */
  baseline?: Period & {
    note: string;
    excluded?: Record<string, string[]>;
    minSamples?: number;
    samples?: { day: string; count: number }[];
  };
}

export type TurnKind = "running" | "answer" | "clarify" | "rejected" | "forbidden" | "invalid" | "error" | "stopped";

export interface Turn {
  id: string;
  question: string;
  kind: TurnKind;
  title: string;
  text: string;
  notice?: string;
  table?: TableData;
  basis?: Basis;
  attribution?: Attribution;
  /** 归因计算期间先展示的口径和基期。 */
  preview?: Basis;
  suggestions: string[];
  steps: TurnStep[];
  live: string[];
  durationMs: number;
  /** 可评价的执行。 */
  run?: TurnRun;
  clarify?: { interruptId: string; options: { key: string; name: string }[]; error?: string };
  chosen?: string;
}

/** 本页面正在接收的一次运行。 */
export interface LiveRun {
  turnId: string;
  question: string;
  steps: string[];
  preview?: Basis;
}

export const STEP_LABELS: Record<string, string> = {
  recall: "识别指标",
  parse: "理解问题",
  apply: "应用选择",
  execute: "执行查询",
  repair: "修正查询",
  conclude: "生成并校验结论",
  attribute: "确定基期并拆解",
  investigate: "取证、推断并复核",
};

const REASONS: Record<string, string> = {
  max_steps: "本次分析的步骤过多，已停止。请简化问题后重试。",
  timeout: "本次分析超时，已停止。请稍后重试。",
  max_cost: "本次分析的费用已达上限，已停止。请简化问题后重试。",
  model_error: "模型服务暂时不可用，请稍后重试。",
  no_result: "没能按所选指标完成查询，请重试、改选其他指标或取消。",
};

export const reasonText = (code?: string | null) => REASONS[code ?? ""] ?? "这次分析没有完成，请稍后重试。";

export function starters(scope: string): string[] {
  return scope === "all"
    ? ["近 7 天 GMV 趋势", "各区域 GMV 对比", "近 30 天各渠道转化率"]
    : ["近 7 天 GMV 趋势", "各渠道转化率对比", "近 30 天各品类退款率"];
}

export const periodText = (p: Period) => (p.start === p.end ? p.start : `${p.start} 至 ${p.end}`);

export function formatAxis(value: number, unit: Unit | null): string {
  if (unit === "ratio") return `${Number((value * 100).toFixed(2))}%`;
  if (unit === "multiple") return String(Number(value.toFixed(2)));
  const abs = Math.abs(value);
  if (abs >= 1e8) return `${Number((value / 1e8).toFixed(1))}亿`;
  if (abs >= 1e4) return `${Number((value / 1e4).toFixed(1))}万`;
  return String(Number(value.toFixed(abs < 10 ? 2 : 0)));
}

/** 涨红跌绿。 */
export function changeColor(value: string | number | null | undefined): string {
  const n = Number(value ?? 0);
  if (Math.abs(n) < 0.00005) return "text-zinc-500";
  return n > 0 ? "text-red-600" : "text-emerald-600";
}

export function newId(): string {
  // crypto.randomUUID 只在安全上下文可用。
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function blank(id: string, question: string): Turn {
  return { id, question, kind: "error", title: "执行出错", text: reasonText(), suggestions: [], steps: [], live: [], durationMs: 0 };
}

/** 把服务端的会话内容和执行记录整理成每轮一张卡片。 */
export function toTurns(snapshot: ThreadSnapshot | undefined, runs: TurnRun[], live: LiveRun | null): Turn[] {
  const messages = snapshot?.messages ?? [];
  const byTurn = new Map<string, Partial<Record<StoredContentBlock["kind"], StoredContentBlock>>>();
  for (const block of snapshot?.contentBlocks ?? []) {
    byTurn.set(block.turnId, { ...byTurn.get(block.turnId), [block.kind]: block });
  }

  const turns = messages.map((message, index): Turn => {
    const turn = blank(message.id, message.content);
    const own = runs.filter((r) => r.turnId === message.id);
    const last = own.at(-1);
    turn.steps = own.flatMap((r) => r.steps);
    turn.durationMs = own.reduce((sum, r) => sum + (r.durationMs ?? 0), 0);

    // 同一会话同时只有一轮，正在运行的总是最后一轮。
    const serverRunning = Boolean(snapshot?.running) && index === messages.length - 1;
    if (live ? live.turnId === message.id : serverRunning) {
      return { ...turn, kind: "running", preview: live?.preview, live: live?.steps ?? (last?.status === "running" ? last.steps.map((s) => s.name) : []) };
    }

    const b = byTurn.get(message.id) ?? {};
    const code = b.notice?.extra.code;
    if (b.table) turn.table = b.table.extra as unknown as TableData;
    if (b.evidence) turn.basis = b.evidence.extra as unknown as Basis;
    if (b.notice && code === "before_data_start") turn.notice = b.notice.body;
    if (b.clarification && turn.basis) turn.chosen = turn.basis.metrics.map((m) => m.name).join("、");
    turn.run = own.findLast((r) => r.status === "succeeded" || r.status === "invalid");

    const pending = snapshot?.interrupt?.turnId === message.id ? snapshot.interrupt.interrupts[0] : undefined;
    const set = (kind: TurnKind, title: string, text: string): Turn => ({ ...turn, kind, title, text });

    if (pending) {
      const options = (b.clarification?.extra.options ?? []) as { key: string; name: string }[];
      turn.clarify = {
        interruptId: pending.id,
        options,
        error: last?.status === "failed" ? reasonText(last.reason) : undefined,
      };
      return set("clarify", "需要确认一下", pending.message ?? b.clarification?.body ?? "");
    }
    const attribution = (b.conclusion ?? b.error)?.extra.attribution as Attribution | undefined;
    if (attribution && turn.basis) turn.attribution = attribution;
    if (b.conclusion && turn.table) {
      turn.suggestions = (b.conclusion.extra.suggestions ?? []) as string[];
      return set("answer", b.conclusion.title, b.conclusion.body);
    }
    if (b.rejection) {
      const denied = b.rejection.extra.status === "forbidden";
      return set(denied ? "forbidden" : "rejected", denied ? "没有权限查看" : "暂时无法回答", b.rejection.body);
    }
    if (b.notice && (code === "stopped" || code === "cancelled")) {
      return set("stopped", b.notice.title, b.notice.body);
    }
    if (b.error) {
      return set(b.error.extra.code === "check_failed" && turn.table ? "invalid" : "error", b.error.title, b.error.body);
    }
    if (last?.status === "cancelled") return set("stopped", "已停止", "已停止这次分析，没有生成结果。");
    return set("error", "执行出错", reasonText(last?.reason));
  });

  if (live && !turns.some((t) => t.id === live.turnId)) {
    turns.push({ ...blank(live.turnId, live.question), kind: "running", live: live.steps, preview: live.preview });
  }
  return turns;
}
