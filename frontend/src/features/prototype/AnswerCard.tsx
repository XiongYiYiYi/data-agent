import {
  Ban,
  Check,
  ChevronRight,
  CircleAlert,
  CircleHelp,
  CircleStop,
  FileSearch,
  ListPlus,
  RotateCcw,
  ShieldAlert,
  ThumbsDown,
  ThumbsUp,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import { metricOf } from "./catalog";
import { CompareChart, ResultTable, TrendChart } from "./Chart";
import { changeColor, formatChange, formatValue } from "./format";
import { STEP_NAMES, type Answer, type Outcome, type Query } from "./mock";

export interface Turn {
  id: number;
  question: string;
  outcome?: Outcome;
  progress: number;
  resolved?: string;
  /** 本轮的查询条件，重试时沿用。 */
  query?: Query;
  clarified?: boolean;
}

interface Props {
  turn: Turn;
  selected: boolean;
  busy: boolean;
  onAsk: (text: string) => void;
  onRetry: () => void;
  onResolve: (label: string, query?: Query) => void;
  onEvidence: () => void;
}

export function Chips({ items, onPick, disabled }: { items: string[]; onPick: (t: string) => void; disabled?: boolean }) {
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((item) => (
        <button
          key={item}
          type="button"
          disabled={disabled}
          onClick={() => onPick(item)}
          className="rounded-full border border-zinc-200 bg-white px-3 py-1.5 text-left text-sm text-zinc-700 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 disabled:opacity-50"
        >
          {item}
        </button>
      ))}
    </div>
  );
}

function Notice({ icon: Icon, title, tone, children }: { icon: LucideIcon; title: string; tone: string; children: ReactNode }) {
  return (
    <div className={`rounded-xl border p-4 text-sm ${tone}`}>
      <div className="mb-1.5 flex items-center gap-2 font-semibold">
        <Icon size={16} aria-hidden />
        {title}
      </div>
      <div className="space-y-3 leading-6">{children}</div>
    </div>
  );
}

function Definition({ answer }: { answer: Answer }) {
  const metric = metricOf(answer.query.metric);
  const rows = [
    ["指标口径", `${metric.name}：${metric.definition}${answer.query.region && answer.scope === "全部区域" ? `筛选：${answer.query.region}。` : ""}`],
    ["时间范围", `${answer.range}（对比 ${answer.compareRange}）`],
    ["数据权限", answer.scope],
  ];
  return (
    <dl className="grid grid-cols-[4.5rem_1fr] gap-x-3 gap-y-1 rounded-lg bg-zinc-50 px-3 py-2.5 text-xs leading-5">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-zinc-500">{k}</dt>
          <dd className="text-zinc-700">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Steps({ answer }: { answer: Answer }) {
  const total = answer.steps.reduce((s, step) => s + step.ms, 0);
  return (
    <details className="group text-xs text-zinc-500">
      <summary className="flex cursor-pointer list-none items-center gap-1 select-none hover:text-zinc-800">
        <ChevronRight size={14} className="transition-transform group-open:rotate-90" aria-hidden />
        分析过程 · {answer.steps.length} 步 · {(total / 1000).toFixed(1)} 秒
      </summary>
      <ol className="mt-2 ml-1.5 space-y-1.5 border-l border-zinc-200 pl-4">
        {answer.steps.map((step) => (
          <li key={step.name} className="flex max-w-60 justify-between">
            <span className="flex items-center gap-1.5 text-zinc-700"><Check size={12} className="text-blue-600" aria-hidden />{step.name}</span>
            <span className="tabular-nums">{step.ms} 毫秒</span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function EvidenceButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="flex items-center gap-1.5 rounded-md px-2 py-1.5 text-xs text-zinc-600 hover:bg-zinc-100">
      <FileSearch size={14} aria-hidden />查看依据
    </button>
  );
}

function Success({ answer, busy, onAsk, onEvidence }: { answer: Answer } & Pick<Props, "busy" | "onAsk" | "onEvidence">) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const [vote, setVote] = useState<"up" | "down" | null>(null);
  const metric = metricOf(answer.query.metric);
  const voteButton = (kind: "up" | "down", label: string, Icon: LucideIcon) => (
    <button
      type="button"
      aria-label={label}
      aria-pressed={vote === kind}
      onClick={() => setVote(vote === kind ? null : kind)}
      className={`rounded-md p-1.5 ${vote === kind ? "bg-blue-50 text-blue-700" : "text-zinc-500 hover:bg-zinc-100"}`}
    >
      <Icon size={15} />
    </button>
  );

  return (
    <div className="space-y-3">
      <Steps answer={answer} />
      <div className="space-y-4 rounded-xl border border-zinc-200 bg-white p-4 shadow-xs sm:p-5">
        <div>
          <div className="text-xs text-zinc-500">{metric.name} · 近 {answer.query.days} 天</div>
          <div className="mt-1 flex flex-wrap items-baseline gap-x-3">
            <span className="text-2xl font-semibold tracking-tight tabular-nums">{formatValue(answer.total, metric.unit)}</span>
            <span className={`text-sm font-medium tabular-nums ${changeColor(answer.total, answer.previous)}`}>
              {formatChange(answer.total, answer.previous, metric.unit)}
              <span className="ml-1 font-normal text-zinc-400">较上期</span>
            </span>
          </div>
          <p className="mt-2 text-[15px] leading-7 text-zinc-800">{answer.conclusion}</p>
        </div>
        <div>
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-medium">{answer.chart === "line" ? "每日趋势" : `按${answer.query.dimension}对比`}</h3>
            <div className="flex rounded-md bg-zinc-100 p-0.5 text-xs">
              {(["chart", "table"] as const).map((v) => (
                <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)} className={`rounded px-2.5 py-1 ${view === v ? "bg-white shadow-xs" : "text-zinc-500"}`}>
                  {v === "chart" ? "图表" : "表格"}
                </button>
              ))}
            </div>
          </div>
          {view === "table" ? (
            <ResultTable points={answer.points} unit={metric.unit} dimension={answer.query.dimension} />
          ) : answer.chart === "line" ? (
            <TrendChart points={answer.points} unit={metric.unit} />
          ) : (
            <CompareChart points={answer.points} unit={metric.unit} />
          )}
        </div>
        <Definition answer={answer} />
        <div className="flex flex-wrap items-center gap-1 border-t border-zinc-100 pt-3">
          {voteButton("up", "有帮助", ThumbsUp)}
          {voteButton("down", "没帮助", ThumbsDown)}
          {vote && <span className="text-xs text-zinc-500">感谢反馈</span>}
          <div className="ml-auto flex items-center gap-1">
            <EvidenceButton onClick={onEvidence} />
            <button type="button" disabled title="行动闭环阶段开放" className="flex cursor-not-allowed items-center gap-1.5 rounded-md border border-zinc-200 px-2.5 py-1 text-xs text-zinc-400">
              <ListPlus size={14} aria-hidden />创建任务
            </button>
          </div>
        </div>
      </div>
      <Chips items={answer.followUps} onPick={onAsk} disabled={busy} />
    </div>
  );
}

function Retry({ label, onClick, busy }: { label: string; onClick: () => void; busy: boolean }) {
  return (
    <button type="button" disabled={busy} onClick={onClick} className="flex items-center gap-1.5 rounded-md border border-current/30 bg-white px-3 py-1 text-sm disabled:opacity-50">
      <RotateCcw size={14} aria-hidden />{label}
    </button>
  );
}

export function AnswerCard({ turn, selected, busy, onAsk, onRetry, onResolve, onEvidence }: Props) {
  const o = turn.outcome;
  let body: ReactNode;
  if (!o) {
    body = (
      <ol className="space-y-2 rounded-xl border border-zinc-200 bg-white p-4 text-sm" aria-live="polite">
        {STEP_NAMES.slice(0, turn.progress + 1).map((name, i) => (
          <li key={name} className={`flex items-center gap-2 ${i < turn.progress ? "text-zinc-500" : "text-zinc-900"}`}>
            {i < turn.progress ? <Check size={14} className="text-blue-600" /> : <span className="size-3.5 animate-spin rounded-full border-2 border-blue-600 border-t-transparent" />}
            {name}
          </li>
        ))}
      </ol>
    );
  } else if (o.kind === "answer") {
    body = <Success answer={o.answer} busy={busy} onAsk={onAsk} onEvidence={onEvidence} />;
  } else if (o.kind === "invalid") {
    body = (
      <div className="space-y-3">
        <Notice icon={TriangleAlert} title="结论未通过数字校验" tone="border-amber-200 bg-amber-50 text-amber-900">{o.reason}</Notice>
        <div className="space-y-3 rounded-xl border border-zinc-200 bg-white p-4">
          <ResultTable points={o.answer.points} unit={metricOf(o.answer.query.metric).unit} dimension={o.answer.query.dimension} />
          <Definition answer={o.answer} />
          <div className="flex justify-end"><EvidenceButton onClick={onEvidence} /></div>
        </div>
      </div>
    );
  } else if (o.kind === "clarify") {
    body = (
      <Notice icon={CircleHelp} title="需要确认一下" tone="border-blue-200 bg-blue-50 text-blue-950">
        <p>{o.question}</p>
        {turn.resolved ? (
          <p className="text-blue-700">{turn.resolved}</p>
        ) : (
          <div className="space-y-2">
            {o.options.map((opt) => (
              <button key={opt.label} type="button" onClick={() => onResolve(opt.label, opt.query)} className="block w-full rounded-lg border border-blue-200 bg-white px-3 py-2 text-left hover:border-blue-500">
                <span className="font-medium">{opt.label}</span>
                <span className="block text-xs leading-5 text-zinc-500">{opt.hint}</span>
              </button>
            ))}
            <button type="button" onClick={() => onResolve("已取消")} className="text-xs text-blue-700 underline">取消提问</button>
          </div>
        )}
      </Notice>
    );
  } else if (o.kind === "rejected" || o.kind === "denied") {
    const denied = o.kind === "denied";
    body = (
      <Notice
        icon={denied ? ShieldAlert : Ban}
        title={denied ? "没有权限查看" : "暂时无法回答"}
        tone={denied ? "border-violet-200 bg-violet-50 text-violet-950" : "border-zinc-200 bg-zinc-50 text-zinc-800"}
      >
        <p>{o.reason}</p>
        <Chips items={o.suggestions} onPick={onAsk} disabled={busy} />
      </Notice>
    );
  } else if (o.kind === "error") {
    body = (
      <Notice icon={CircleAlert} title={`“${o.failedStep}”出错`} tone="border-rose-300 bg-rose-50 text-rose-900">
        <p>{o.reason}</p>
        <Retry label="重试" busy={busy} onClick={onRetry} />
      </Notice>
    );
  } else {
    body = (
      <Notice icon={CircleStop} title="已停止" tone="border-dashed border-zinc-300 bg-white text-zinc-600">
        <p>{o.doneSteps.length ? `已完成：${o.doneSteps.join("、")}。` : "还没有完成任何步骤。"}本次没有生成结果。</p>
        <Retry label="重新提问" busy={busy} onClick={onRetry} />
      </Notice>
    );
  }

  return (
    <article data-testid="turn" data-kind={o?.kind ?? "running"} className="scroll-mt-6 space-y-3">
      <div className="flex justify-end">
        <p className="max-w-[85%] rounded-2xl rounded-br-sm bg-zinc-900 px-4 py-2 text-[15px] leading-6 break-words text-white">{turn.question}</p>
      </div>
      <div className={selected ? "relative sm:before:absolute sm:before:inset-y-2 sm:before:-left-3 sm:before:w-0.5 sm:before:rounded sm:before:bg-blue-500" : ""}>{body}</div>
    </article>
  );
}
