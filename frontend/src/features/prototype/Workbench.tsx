import { ArrowUp, PanelLeft, PanelRight, Plus, Square, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { AnswerCard, Chips, type Turn } from "./AnswerCard";
import { scopeOf, type Account } from "./catalog";
import { EvidencePanel } from "./EvidencePanel";
import { STEP_NAMES, respond, runQuery, scenariosFor, suggestionsFor, type Outcome, type Query } from "./mock";

interface Session {
  id: number;
  title: string;
  turns: Turn[];
}

const STEP_MS = 600;

function answerOf(outcome?: Outcome) {
  return outcome && (outcome.kind === "answer" || outcome.kind === "invalid") ? outcome.answer : undefined;
}

function lastAnswer(turns: Turn[]) {
  return turns.findLast((t) => answerOf(t.outcome));
}

function seed(account: Account): Session[] {
  return suggestionsFor(account).map((title, i) => ({
    id: i + 1,
    title,
    turns: [{ id: i + 1, question: title, progress: 0, outcome: respond(title, account) }],
  }));
}

export function Workbench({ account }: { account: Account }) {
  const [sessions, setSessions] = useState(() => seed(account));
  const [activeId, setActiveId] = useState<number | null>(1);
  const [selected, setSelected] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [drawer, setDrawer] = useState<"sessions" | "evidence" | null>(null);
  const nextId = useRef(100);
  const timer = useRef<number | undefined>(undefined);
  const bottom = useRef<HTMLDivElement>(null);

  const session = sessions.find((s) => s.id === activeId);
  const turns = session?.turns ?? [];
  const running = turns.find((t) => !t.outcome);
  const waiting = turns.some((t) => t.outcome?.kind === "clarify" && !t.resolved);
  const busy = Boolean(running) || waiting;
  const focused = turns.find((t) => t.id === selected && answerOf(t.outcome)) ?? lastAnswer(turns);

  useEffect(() => () => window.clearInterval(timer.current), []);
  useEffect(() => {
    // 让最新一轮从顶部开始显示。
    bottom.current?.querySelector("[data-testid=turn]:last-of-type")?.scrollIntoView({ block: "start" });
  }, [activeId, turns.length, running?.id]);

  function patch(sessionId: number, turnId: number, change: Partial<Turn>) {
    setSessions((all) =>
      all.map((s) => (s.id === sessionId ? { ...s, turns: s.turns.map((t) => (t.id === turnId ? { ...t, ...change } : t)) } : s)),
    );
  }

  function start(question: string, outcome: Outcome, query?: Query, clarified?: boolean) {
    const turn: Turn = { id: nextId.current++, question, progress: 0, query, clarified };
    const sessionId = session?.id ?? nextId.current++;
    if (session) {
      setSessions((all) => all.map((s) => (s.id === sessionId ? { ...s, turns: [...s.turns, turn] } : s)));
    } else {
      setSessions((all) => [{ id: sessionId, title: question, turns: [turn] }, ...all]);
      setActiveId(sessionId);
    }
    setSelected(null);
    const steps = answerOf(outcome) ? STEP_NAMES.length : 2;
    let progress = 0;
    timer.current = window.setInterval(() => {
      progress += 1;
      if (progress < steps) {
        patch(sessionId, turn.id, { progress });
      } else {
        window.clearInterval(timer.current);
        patch(sessionId, turn.id, { outcome });
      }
    }, STEP_MS);
  }

  function ask(question: string, previous?: Query) {
    const q = question.trim();
    if (!q || busy) return;
    setText("");
    const context = previous ?? answerOf(lastAnswer(turns)?.outcome)?.query;
    start(q, respond(q, account, context), context);
  }

  function retry(turn: Turn) {
    if (busy) return;
    const q = turn.question.replace(/^演示执行出错：/, "");
    if (turn.clarified && turn.query) {
      start(q, { kind: "answer", answer: runQuery(turn.query, account) }, turn.query, true);
    } else {
      start(q, respond(q, account, turn.query), turn.query);
    }
  }

  function stop() {
    if (!running || !session) return;
    window.clearInterval(timer.current);
    patch(session.id, running.id, { outcome: { kind: "stopped", doneSteps: STEP_NAMES.slice(0, running.progress) } });
  }

  function resolve(turn: Turn, label: string, query?: Query) {
    if (!session) return;
    patch(session.id, turn.id, { resolved: query ? `已选择：${label}` : label });
    if (query) start(`看${label}`, { kind: "answer", answer: runQuery(query, account) }, query, true);
  }

  function open(id: number | null) {
    setDrawer(null);
    if (id === activeId) return;
    if (running) stop();
    setActiveId(id);
    setSelected(null);
  }

  const sessionList = (
    <div className="flex h-full flex-col gap-3 p-3">
      <button type="button" onClick={() => open(null)} className="flex items-center justify-center gap-1.5 rounded-lg bg-zinc-900 py-2 text-sm font-medium text-white hover:bg-zinc-700">
        <Plus size={16} aria-hidden />新会话
      </button>
      <div className="px-2 text-xs font-medium text-zinc-400">最近会话</div>
      <ul className="space-y-0.5 overflow-y-auto">
        {sessions.map((s) => (
          <li key={s.id}>
            <button type="button" onClick={() => open(s.id)} aria-current={s.id === activeId} className={`w-full truncate rounded-md px-2 py-2 text-left text-sm ${s.id === activeId ? "bg-zinc-200/70 font-medium" : "text-zinc-600 hover:bg-zinc-100"}`}>
              {s.title}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
  const evidence = <EvidencePanel answer={answerOf(focused?.outcome)} question={focused?.question} />;
  const iconButton = "rounded-md p-2 text-zinc-600 hover:bg-zinc-100";

  return (
    <div className="flex h-full min-h-0">
      <aside aria-label="会话列表" className="hidden w-60 shrink-0 border-r border-zinc-200 bg-zinc-50 md:block">{sessionList}</aside>

      <section aria-label="对话区" className="flex min-w-0 flex-1 flex-col bg-zinc-50/50">
        <div className="flex items-center gap-1 border-b border-zinc-200 bg-white px-2 py-1.5 xl:hidden">
          <button type="button" aria-label="打开会话列表" onClick={() => setDrawer("sessions")} className={`${iconButton} md:hidden`}><PanelLeft size={18} /></button>
          <span className="flex-1 truncate px-2 text-sm font-medium">{session?.title ?? "新会话"}</span>
          <button type="button" aria-label="打开依据面板" onClick={() => setDrawer("evidence")} className={iconButton}><PanelRight size={18} /></button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto">
          <div ref={bottom} className="mx-auto max-w-3xl space-y-8 px-4 py-6 sm:px-6">
            {turns.length === 0 && (
              <div className="space-y-4 pt-10 sm:pt-20">
                <h1 className="text-2xl font-semibold tracking-tight">今天想了解什么？</h1>
                <p className="text-sm text-zinc-500">可以查询 GMV、转化率、退款率等 10 个指标。当前数据范围：{scopeOf(account)}。</p>
                <Chips items={suggestionsFor(account)} onPick={(q) => ask(q)} />
              </div>
            )}
            {turns.map((turn) => (
              <AnswerCard
                key={turn.id}
                turn={turn}
                selected={turns.length > 1 && focused?.id === turn.id}
                busy={busy}
                onAsk={(q) => ask(q, answerOf(turn.outcome)?.query)}
                onRetry={() => retry(turn)}
                onResolve={(label, query) => resolve(turn, label, query)}
                onEvidence={() => {
                  setSelected(turn.id);
                  setDrawer("evidence");
                }}
              />
            ))}
          </div>
        </div>

        <div className="mx-auto w-full max-w-3xl px-4 pt-2 pb-4 sm:px-6">
          <div className="mb-2 flex items-center gap-1.5 overflow-x-auto text-xs sm:flex-wrap whitespace-nowrap">
            <span className="text-zinc-400">演示状态</span>
            {scenariosFor(account).map((s) => (
              <button key={s.label} type="button" disabled={busy} onClick={() => ask(s.question)} className="rounded border border-dashed border-zinc-300 px-2 py-0.5 text-zinc-500 hover:text-zinc-900 disabled:opacity-40">
                {s.label}
              </button>
            ))}
            <span className="text-zinc-400">· 运行中点停止可看停止状态</span>
          </div>
          <form
            className="flex items-end gap-2 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-blue-500"
            onSubmit={(e) => {
              e.preventDefault();
              ask(text);
            }}
          >
            <textarea
              aria-label="输入问题"
              rows={1}
              maxLength={2000}
              value={text}
              disabled={waiting}
              placeholder={waiting ? "请先完成上面的确认" : "输入经营问题，例如：各渠道客单价"}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                // 输入法拼写中按回车不发送。
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                  e.preventDefault();
                  ask(text);
                }
              }}
              className="min-h-9 flex-1 resize-none bg-transparent px-2 py-1.5 text-[15px] outline-none"
            />
            {running ? (
              <button key="stop" type="button" aria-label="停止" onClick={stop} className="rounded-xl bg-zinc-900 p-2.5 text-white"><Square size={16} fill="currentColor" /></button>
            ) : (
              <button key="send" type="submit" aria-label="发送" disabled={!text.trim() || waiting} className="rounded-xl bg-blue-600 p-2.5 text-white disabled:bg-zinc-200 disabled:text-zinc-400"><ArrowUp size={16} /></button>
            )}
          </form>
        </div>
      </section>

      <aside aria-label="依据面板" className="hidden w-80 shrink-0 flex-col border-l border-zinc-200 bg-white xl:flex">
        <h2 className="border-b border-zinc-200 px-4 py-3 text-sm font-semibold">依据</h2>
        <div className="min-h-0 flex-1 overflow-y-auto">{evidence}</div>
      </aside>

      {drawer && (
        <div className="fixed inset-0 z-20 flex bg-black/30 xl:hidden" onClick={() => setDrawer(null)}>
          <div role="dialog" aria-label={drawer === "sessions" ? "会话列表" : "依据面板"} onClick={(e) => e.stopPropagation()} className={`flex h-full w-[85%] max-w-sm flex-col bg-white ${drawer === "evidence" ? "ml-auto" : ""}`}>
            <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-2">
              <h2 className="text-sm font-semibold">{drawer === "sessions" ? "会话" : "依据"}</h2>
              <button type="button" aria-label="关闭" onClick={() => setDrawer(null)} className={iconButton}><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">{drawer === "sessions" ? sessionList : evidence}</div>
          </div>
        </div>
      )}
    </div>
  );
}
