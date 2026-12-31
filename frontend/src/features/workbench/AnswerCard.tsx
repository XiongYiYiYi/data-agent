import {
  Ban,
  Check,
  ChevronRight,
  CircleAlert,
  CircleHelp,
  CircleStop,
  FileSearch,
  RotateCcw,
  ShieldAlert,
  ThumbsDown,
  ThumbsUp,
  TriangleAlert,
  X,
  type LucideIcon,
} from "lucide-react";
import { lazy, Suspense, useState, type ReactNode } from "react";

import { AttrBasis, AttrBody } from "./AttrCard";
import { launchText } from "./attribution";
import { changeColor, periodText, STEP_LABELS, type Basis, type Rating, type TableData, type Turn } from "./model";

const Chart = lazy(() => import("./Chart"));

interface Props {
  turn: Turn;
  selected: boolean;
  busy: boolean;
  /** 追问只作用于最近一次查询，所以只在那一轮给出建议。 */
  followable: boolean;
  /** 重试和替代问题只给最后一轮，避免套用后来的查询上下文。 */
  latest: boolean;
  alternatives: string[];
  /** 归因结论下的创建任务入口。 */
  action?: ReactNode;
  onAsk: (text: string) => void;
  onResolve: (interruptId: string, metric: string | null) => void;
  onEvidence: (evidence?: string) => void;
  onRate: (runId: string, rating: Rating | null) => void;
}

export function Chips({ items, onPick, disabled }: { items: string[]; onPick: (t: string) => void; disabled?: boolean }) {
  if (items.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((item) => (
        <button
          key={item}
          type="button"
          disabled={disabled}
          onClick={() => onPick(item)}
          className="rounded-full border border-zinc-200 bg-white px-3 py-1.5 text-left text-sm leading-5 text-zinc-700 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 disabled:opacity-50"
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

function Definition({ basis }: { basis: Basis }) {
  const rows: [string, ReactNode][] = [
    ["指标口径", basis.metrics.map((m) => <div key={m.key}>{m.name}：{m.description}</div>)],
    ["时间范围", periodText(basis.period) + (basis.previousPeriod ? `（对比 ${periodText(basis.previousPeriod)}）` : "")],
  ];
  if (basis.baseline) rows.push(["基期", `${periodText(basis.baseline)}（${basis.baseline.note}）`]);
  if (basis.filters.length) rows.push(["筛选条件", basis.filters.map((f) => `${f.name}：${f.values.join("、")}`).join("；")]);
  rows.push(["数据权限", `${basis.scope}，数据截至 ${basis.dataAsOf}`]);
  return (
    <dl aria-label="口径说明" className="grid grid-cols-[4.5rem_1fr] gap-x-3 gap-y-1 rounded-lg bg-zinc-50 px-3 py-2.5 text-xs leading-5">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-zinc-500">{k}</dt>
          <dd className="text-zinc-700">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const spent = (ms: number) => (ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(1)} 秒`);
const stepLabel = (name: string) => STEP_LABELS[name] ?? name;

function Steps({ turn }: { turn: Turn }) {
  if (turn.steps.length === 0) return null;
  return (
    <details className="group text-xs text-zinc-500">
      <summary className="flex w-fit cursor-pointer list-none items-center gap-1 select-none hover:text-zinc-800">
        <ChevronRight size={14} className="transition-transform group-open:rotate-90" aria-hidden />
        分析过程 · {turn.steps.length} 步 · {spent(turn.durationMs)}
      </summary>
      <ol className="mt-2 ml-1.5 space-y-1.5 border-l border-zinc-200 pl-4">
        {turn.steps.map((step, i) => (
          <li key={i} className="flex max-w-60 justify-between">
            <span className="flex items-center gap-1.5 text-zinc-700">
              {step.status === "ok" ? <Check size={12} className="text-blue-600" aria-hidden /> : <X size={12} className="text-rose-500" aria-label="未完成" />}
              {stepLabel(step.name)}
            </span>
            <span className="tabular-nums">{step.durationMs} 毫秒</span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function ResultTable({ table }: { table: TableData }) {
  const align = (unit: unknown) => (unit ? "text-right" : "text-left");
  return (
    <div className="space-y-1.5">
      <div className="max-h-80 overflow-auto rounded-lg border border-zinc-200">
        <table aria-label="查询结果" className="w-full text-sm tabular-nums">
          <thead className="sticky top-0 bg-zinc-50 text-xs text-zinc-500">
            <tr>
              {table.columns.map((c) => (
                <th key={c.key} className={`px-3 py-2 font-medium whitespace-nowrap ${align(c.unit)}`}>{c.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.display.map((row, i) => (
              <tr key={i} className="border-t border-zinc-100">
                {table.columns.map((c) => (
                  <td key={c.key} className={`px-3 py-2 whitespace-nowrap ${align(c.unit)} ${c.unit === "change" ? changeColor(table.rows[i][c.key]) : c.key.endsWith("__previous") ? "text-zinc-500" : ""}`}>
                    {row[c.key]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {table.truncated && <p className="text-xs text-zinc-500">结果较多，只显示前 {table.rows.length} 行。</p>}
    </div>
  );
}

/** 没有拆分维度时，把每个指标列成数值块。 */
function Figures({ table }: { table: TableData }) {
  const row = table.display[0];
  const raw = table.rows[0];
  const metrics = table.columns.filter((c) => c.unit && !c.key.includes("__"));
  return (
    <div data-testid="figures" className={`grid gap-3 ${metrics.length > 1 ? "grid-cols-[repeat(auto-fill,minmax(10.5rem,1fr))]" : ""}`}>
      {metrics.map((c) => {
        const change = `${c.key}__change`;
        const before = `${c.key}__previous`;
        return (
          <div key={c.key} className={metrics.length > 1 ? "min-w-0 rounded-lg border border-zinc-100 p-3" : ""}>
            <div className="text-xs text-zinc-500">{c.label}</div>
            <div className={`mt-1 font-semibold tracking-tight break-words tabular-nums ${metrics.length > 1 ? "text-lg" : "text-2xl"}`}>{row[c.key]}</div>
            {change in row && (
              <div className="mt-0.5 flex flex-wrap gap-x-1.5 text-xs tabular-nums">
                <span className={`font-medium ${changeColor(raw[change])}`}>{row[change]}</span>
                <span className="text-zinc-400">上期 {row[before]}</span>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function Result({ table }: { table: TableData }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  if (table.rows.length === 0) return null;
  if (table.rows.length === 1 && table.columns.every((c) => c.unit)) return <Figures table={table} />;
  const chart = table.chart;
  if (!chart) return <ResultTable table={table} />;
  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-medium">{chart.title}</h3>
        <div className="flex rounded-md bg-zinc-100 p-0.5 text-xs">
          {(["chart", "table"] as const).map((v) => (
            <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)} className={`rounded px-2.5 py-1 ${view === v ? "bg-white shadow-xs" : "text-zinc-500"}`}>
              {v === "chart" ? "图表" : "表格"}
            </button>
          ))}
        </div>
      </div>
      {view === "table" ? (
        <ResultTable table={table} />
      ) : (
        <Suspense fallback={<div className="h-56" />}>
          <Chart table={table} chart={chart} />
        </Suspense>
      )}
    </div>
  );
}

function Actions({ turn, onRate, onEvidence }: Pick<Props, "turn" | "onRate" | "onEvidence">) {
  const run = turn.run;
  const vote = (kind: Rating, label: string, Icon: LucideIcon) =>
    run && (
      <button
        type="button"
        aria-label={label}
        title={label}
        aria-pressed={run.rating === kind}
        onClick={() => onRate(run.runId, run.rating === kind ? null : kind)}
        className={`rounded-md p-1.5 ${run.rating === kind ? "bg-blue-50 text-blue-700" : "text-zinc-500 hover:bg-zinc-100"}`}
      >
        <Icon size={15} />
      </button>
    );
  return (
    <div className="flex flex-wrap items-center gap-1 border-t border-zinc-100 pt-3">
      {vote("up", "有帮助", ThumbsUp)}
      {vote("down", "没帮助", ThumbsDown)}
      {run?.rating && <span className="text-xs text-zinc-500">感谢反馈</span>}
      <button type="button" onClick={() => onEvidence()} className="ml-auto flex items-center gap-1.5 rounded-md px-2 py-1.5 text-xs text-zinc-600 hover:bg-zinc-100">
        <FileSearch size={14} aria-hidden />查看依据
      </button>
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

const Spinner = () => <span className="size-3.5 shrink-0 animate-spin rounded-full border-2 border-blue-600 border-t-transparent" />;

function Body(props: Props) {
  const { turn, busy, followable, latest, alternatives, onAsk, onResolve } = props;
  const { table, basis, clarify } = turn;
  const caution = turn.notice && (
    <p className="flex gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs leading-5 whitespace-pre-line text-amber-900">
      <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden />
      {turn.notice}
    </p>
  );
  const card = "space-y-4 rounded-xl border border-zinc-200 bg-white p-4 shadow-xs sm:p-5";

  const attr = turn.attribution;
  if (attr && (turn.kind === "answer" || turn.kind === "invalid")) {
    const again = launchText({ metric: attr.metric, ...attr.period, filters: attr.filters });
    return (
      <div className={`${card} space-y-5`} data-status={attr.status}>
        <AttrBody a={attr} basis={basis} text={turn.text} onOpen={props.onEvidence} action={turn.kind === "answer" && props.action} retry={latest && <Retry label="重新分析" busy={busy} onClick={() => onAsk(again)} />} />
        <Actions {...props} />
      </div>
    );
  }

  switch (turn.kind) {
    case "running":
      if (turn.preview) {
        return (
          <div className={card}>
            <AttrBasis basis={turn.preview} />
            <ol className="space-y-2 text-sm" aria-live="polite">
              {turn.live.map((name, i) => (
                <li key={i} className={`flex items-center gap-2 ${i < turn.live.length - 1 ? "text-zinc-500" : "text-zinc-900"}`}>
                  {i < turn.live.length - 1 ? <Check size={14} className="text-blue-600" aria-hidden /> : <Spinner />}
                  {stepLabel(name)}
                </li>
              ))}
            </ol>
          </div>
        );
      }
      return (
        <>
          <ol className="space-y-2 rounded-xl border border-zinc-200 bg-white p-4 text-sm" aria-live="polite">
            {turn.live.map((name, i) => (
              <li key={i} className={`flex items-center gap-2 ${i < turn.live.length - 1 ? "text-zinc-500" : "text-zinc-900"}`}>
                {i < turn.live.length - 1 ? <Check size={14} className="text-blue-600" aria-hidden /> : <Spinner />}
                {stepLabel(name)}
              </li>
            ))}
            {turn.live.length === 0 && <li className="flex items-center gap-2"><Spinner />正在分析</li>}
          </ol>
        </>
      );
    case "answer":
      return (
        <>
          <div className={card}>
            <div>
              {basis && <div className="text-xs text-zinc-500">{basis.metrics.map((m) => m.name).join("、")} · {periodText(basis.period)}</div>}
              <p data-testid="conclusion" className="mt-1.5 text-[15px] leading-7 whitespace-pre-line text-zinc-800">{turn.text}</p>
            </div>
            {caution}
            {table && <Result table={table} />}
            {basis && <Definition basis={basis} />}
            <Actions {...props} />
          </div>
          {followable && <Chips items={turn.suggestions} onPick={onAsk} disabled={busy} />}
        </>
      );
    case "invalid":
      return (
        <>
          <Notice icon={TriangleAlert} title={turn.title} tone="border-amber-200 bg-amber-50 text-amber-900">{turn.text}</Notice>
          <div className={card}>
            {caution}
            {table && <ResultTable table={table} />}
            {basis && <Definition basis={basis} />}
            <Actions {...props} />
          </div>
        </>
      );
    case "clarify":
      return (
        clarify && (
          <Notice icon={CircleHelp} title={turn.title} tone="border-blue-200 bg-blue-50 text-blue-950">
            <p>{turn.text}</p>
            {clarify.error && <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-rose-800">{clarify.error}</p>}
            <div className="grid gap-2 sm:grid-cols-2">
              {clarify.options.map((o) => (
                <button key={o.key} type="button" disabled={busy} onClick={() => onResolve(clarify.interruptId, o.key)} className="rounded-lg border border-blue-200 bg-white px-3 py-2 text-left font-medium hover:border-blue-500 disabled:opacity-50">
                  {o.name}
                </button>
              ))}
            </div>
            <button type="button" disabled={busy} onClick={() => onResolve(clarify.interruptId, null)} className="text-xs text-blue-700 underline">取消提问</button>
          </Notice>
        )
      );
    case "rejected":
    case "forbidden": {
      const denied = turn.kind === "forbidden";
      return (
        <Notice icon={denied ? ShieldAlert : Ban} title={turn.title} tone={denied ? "border-violet-200 bg-violet-50 text-violet-950" : "border-zinc-200 bg-zinc-100/70 text-zinc-800"}>
          <p>{turn.text}</p>
          {latest && <Chips items={alternatives} onPick={onAsk} disabled={busy} />}
        </Notice>
      );
    }
    case "stopped": {
      const done = turn.steps.filter((s) => s.status === "ok").map((s) => stepLabel(s.name));
      return (
        <Notice icon={CircleStop} title={turn.title} tone="border-dashed border-zinc-300 bg-white text-zinc-600">
          <p>{done.length > 0 && `已完成：${done.join("、")}。`}{turn.text}</p>
          {latest && <Retry label="重新提问" busy={busy} onClick={() => onAsk(turn.question)} />}
        </Notice>
      );
    }
    case "error": {
      const failed = turn.steps.findLast((s) => s.status === "error");
      return (
        <>
          <Notice icon={CircleAlert} title={failed ? `“${stepLabel(failed.name)}”出错` : turn.title} tone="border-rose-300 bg-rose-50 text-rose-900">
            <p>{turn.text}</p>
            {latest && <Retry label="重试" busy={busy} onClick={() => onAsk(turn.question)} />}
          </Notice>
          {table && table.rows.length > 0 && (
            <div className={card}>
              {caution}
              <ResultTable table={table} />
              {basis?.baseline && <Definition basis={basis} />}
              <Actions {...props} />
            </div>
          )}
        </>
      );
    }
  }
}

export function AnswerCard(props: Props) {
  const { turn, selected } = props;
  return (
    <article data-testid="turn" data-kind={turn.kind} className="scroll-mt-6 space-y-3">
      <div className="flex justify-end">
        <p data-testid="question" className="max-w-[85%] rounded-2xl rounded-br-sm bg-zinc-900 px-4 py-2 text-[15px] leading-6 break-words whitespace-pre-wrap text-white">{turn.question}</p>
      </div>
      <div className={`space-y-3 ${selected ? "relative sm:before:absolute sm:before:inset-y-2 sm:before:-left-3 sm:before:w-0.5 sm:before:rounded sm:before:bg-blue-500" : ""}`}>
        {turn.chosen && <p className="text-xs text-blue-700">已选择：{turn.chosen}</p>}
        {turn.kind !== "running" && !turn.attribution?.trace?.length && <Steps turn={turn} />}
        <Body {...props} />
      </div>
    </article>
  );
}
