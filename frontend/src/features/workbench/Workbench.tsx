import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, PanelLeft, PanelRight, Plus, SlidersHorizontal, Square, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import type { IdentityResponse } from "../../api/generated";
import { fetchThreads } from "../../api/workbench";
import { AnswerCard, Chips } from "./AnswerCard";
import { EvidencePanel } from "./EvidencePanel";
import { Launcher } from "./Launcher";
import { newId, starters } from "./model";
import { Suggest } from "./TaskParts";
import { tasksKey } from "./tasks";
import { useConversation } from "./useConversation";

const PAGE_SIZE = 20;
const iconButton = "rounded-md p-2 text-zinc-600 hover:bg-zinc-100";

function SessionList({ userId, activeId, onOpen }: { userId: string; activeId: string | null; onOpen: (id: string | null) => void }) {
  const list = useInfiniteQuery({
    queryKey: ["workbench", userId, "threads"],
    queryFn: ({ pageParam }) => fetchThreads(pageParam, PAGE_SIZE),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page * last.pageSize < last.total ? last.page + 1 : undefined),
  });
  // 翻页期间有新会话时，相邻两页可能重复。
  const items = [...new Map((list.data?.pages ?? []).flatMap((p) => p.items).map((t) => [t.threadId, t])).values()];
  const total = list.data?.pages[0]?.total ?? 0;

  return (
    <div className="flex h-full flex-col gap-3 p-3">
      <button type="button" onClick={() => onOpen(null)} className="flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-zinc-900 py-2 text-sm font-medium text-white hover:bg-zinc-700">
        <Plus size={16} aria-hidden />新会话
      </button>
      <div className="flex justify-between px-2 text-xs font-medium text-zinc-400">
        <span>最近会话</span>
        {total > 0 && <span className="tabular-nums">{total}</span>}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {list.isSuccess && items.length === 0 && <p className="px-2 text-sm text-zinc-400">还没有会话</p>}
        {list.isError && (
          <p className="px-2 text-sm text-rose-700">
            会话列表读取失败。
            <button type="button" className="underline" onClick={() => void list.refetch()}>重试</button>
          </p>
        )}
        <ul className="space-y-0.5">
          {items.map((t) => (
            <li key={t.threadId}>
              <button type="button" title={t.title} onClick={() => onOpen(t.threadId)} aria-current={t.threadId === activeId} className={`w-full truncate rounded-md px-2 py-2 text-left text-sm ${t.threadId === activeId ? "bg-zinc-200/70 font-medium" : "text-zinc-600 hover:bg-zinc-100"}`}>
                {t.title || "未命名会话"}
              </button>
            </li>
          ))}
        </ul>
        {list.hasNextPage && (
          <button type="button" disabled={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()} className="mt-2 w-full rounded-md py-2 text-xs text-zinc-500 hover:bg-zinc-100 disabled:opacity-50">
            {list.isFetchingNextPage ? "正在加载…" : "加载更多"}
          </button>
        )}
      </div>
    </div>
  );
}

/** 从其他页面带来的提问。 */
export interface Handoff { threadId: string; question: string }

export function Workbench({ identity, threadId, hidden = false, handoff, onHandoff }: { identity: IdentityResponse; threadId: string | null; hidden?: boolean; handoff?: Handoff | null; onHandoff?: () => void }) {
  const navigate = useNavigate();
  const chat = useConversation(identity.id, threadId);
  const { turns } = chat;
  const [selected, setSelected] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ id: string } | undefined>();
  const [launching, setLaunching] = useState(false);
  const [text, setText] = useState("");
  const [drawer, setDrawer] = useState<"sessions" | "evidence" | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const shown = useRef(threadId);
  useEffect(() => {
    shown.current = threadId;
  }, [threadId]);

  const busy = chat.running || chat.waiting;
  const blocked = busy || chat.loading || Boolean(chat.loadError);
  const latest = turns.findLast((t) => t.table && t.basis);
  const focused = turns.find((t) => t.id === selected && t.table && t.basis) ?? latest;
  const last = turns.at(-1);
  const examples = starters(identity.scope);

  const scrolled = useRef<string | null>(null);
  useEffect(() => {
    // 让最新一轮从顶部开始显示。隐藏期间无法滚动，留到重新显示时再定位。
    const mark = JSON.stringify([threadId, turns.length, last?.kind]);
    if (hidden || scrolled.current === mark) return;
    scrolled.current = mark;
    const box = scroller.current;
    const node = box?.querySelector<HTMLElement>("[data-testid=turn]:last-of-type");
    if (box && node) box.scrollTop = node.offsetTop - 24;
  }, [hidden, threadId, turns.length, last?.kind]);

  // 工作台在后台保留，回来时刷新任务状态。
  const client = useQueryClient();
  const wasHidden = useRef(hidden);
  useEffect(() => {
    if (wasHidden.current && !hidden) void client.invalidateQueries({ queryKey: tasksKey(identity.id) });
    wasHidden.current = hidden;
  }, [client, hidden, identity.id]);

  const taken = useRef<string | null>(null);
  const start = chat.ask;
  useEffect(() => {
    if (!handoff || taken.current === handoff.threadId) return;
    taken.current = handoff.threadId;
    void start(handoff.threadId, handoff.question);
    onHandoff?.();
  }, [handoff, start, onHandoff]);

  function open(id: string | null) {
    setDrawer(null);
    setLaunching(false);
    setSelected(null);
    void navigate(id ? `/ask/${encodeURIComponent(id)}` : "/ask");
  }

  async function ask(question: string, fromInput = false) {
    const q = question.trim();
    if (!q || blocked) return;
    const id = threadId ?? newId();
    if (!threadId) {
      shown.current = id;
      void navigate(`/ask/${id}`);
    }
    if (fromInput) setText("");
    setSelected(null);
    setFocus(undefined);
    setLaunching(false);
    const accepted = await chat.ask(id, q);
    // 请求没被接受且仍停留在该会话时，把问题放回输入框。
    if (!accepted && fromInput && shown.current === id) setText((now) => now || q);
  }

  const sessions = <SessionList userId={identity.id} activeId={threadId} onOpen={open} />;
  const evidence = <EvidencePanel turn={focused} userId={identity.id} focus={focused?.id === selected ? focus : undefined} />;

  return (
    <div className="flex h-full min-h-0">
      <aside aria-label="会话列表" className="hidden w-60 shrink-0 border-r border-zinc-200 bg-zinc-50 md:block">{sessions}</aside>

      <section aria-label="对话区" className="flex min-w-0 flex-1 flex-col bg-zinc-50/50">
        <div className="flex items-center gap-1 border-b border-zinc-200 bg-white px-2 py-1.5 xl:hidden">
          <button type="button" aria-label="打开会话列表" onClick={() => setDrawer("sessions")} className={`${iconButton} md:hidden`}><PanelLeft size={18} /></button>
          <span className="flex-1 truncate px-2 text-sm font-medium">{turns[0]?.question ?? "新会话"}</span>
          <button type="button" aria-label="打开依据面板" onClick={() => setDrawer("evidence")} className={iconButton}><PanelRight size={18} /></button>
        </div>

        <div ref={scroller} className="relative min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl space-y-8 px-4 py-6 sm:px-6">
            {chat.loading && <p className="pt-10 text-center text-sm text-zinc-400">正在读取会话…</p>}
            {chat.loadError && (
              <div role="alert" className="mt-10 space-y-3 rounded-xl border border-zinc-200 bg-white p-6 text-center text-sm text-zinc-600">
                <p>{chat.loadError}</p>
                <div className="flex justify-center gap-4">
                  <button type="button" className="underline" onClick={chat.reload}>重试</button>
                  <button type="button" className="text-blue-700 underline" onClick={() => open(null)}>开始新会话</button>
                </div>
              </div>
            )}
            {!chat.loading && !chat.loadError && turns.length === 0 && (
              <div className="space-y-4 pt-10 sm:pt-20">
                <h1 className="text-2xl font-semibold tracking-tight">今天想了解什么？</h1>
                <p className="text-sm text-zinc-500">可以查询 GMV、转化率、退款率等 10 个指标。当前数据范围：{identity.scopeLabel}。</p>
                <p className="text-sm text-zinc-500">
                  也可以先看
                  <Link to="/cases" className="mx-1 text-blue-700 underline">
                    预置案例
                  </Link>
                  。今日模型额度用完后，提问会改为提示查看这些案例。
                </p>
                <Chips items={examples} onPick={(q) => void ask(q)} />
                <button type="button" onClick={() => setLaunching(true)} className="flex items-center gap-1.5 text-sm text-blue-700 hover:underline">
                  <SlidersHorizontal size={14} aria-hidden />按条件分析指标变化的原因
                </button>
              </div>
            )}
            {turns.map((turn) => (
              <AnswerCard
                key={turn.id}
                turn={turn}
                selected={turns.length > 1 && focused?.id === turn.id}
                busy={turn.kind === "clarify" ? chat.running : busy}
                followable={turn.id === latest?.id}
                latest={turn.id === last?.id}
                alternatives={examples}
                action={turn.run?.status === "succeeded" && <Suggest source={{ runId: turn.run.runId }} userId={identity.id} />}
                onAsk={(q) => void ask(q)}
                onResolve={(interruptId, metric) => chat.resolve(turn.id, turn.question, interruptId, metric)}
                onRate={chat.rate}
                onEvidence={(evidenceId) => {
                  setSelected(turn.id);
                  setFocus(evidenceId ? { id: evidenceId } : undefined);
                  if (!window.matchMedia("(min-width: 80rem)").matches) setDrawer("evidence");
                }}
              />
            ))}
          </div>
        </div>

        <div className="mx-auto w-full max-w-3xl px-4 pt-2 pb-4 sm:px-6">
          {chat.problem && (
            <div role="alert" className="mb-2 flex items-center gap-2 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-800">
              <span className="flex-1">{chat.problem}</span>
              <button type="button" aria-label="关闭提示" onClick={chat.dismiss}><X size={14} /></button>
            </div>
          )}
          {launching && (
            <div className="mb-2 max-h-[60dvh] overflow-y-auto">
              <Launcher identity={identity} disabled={blocked} onRun={(q) => void ask(q)} onClose={() => setLaunching(false)} />
            </div>
          )}
          <form
            className="flex items-end gap-2 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-blue-500"
            onSubmit={(e) => {
              e.preventDefault();
              void ask(text, true);
            }}
          >
            <button type="button" aria-label="按条件发起归因" title="按条件发起归因" aria-expanded={launching} disabled={blocked} onClick={() => setLaunching(!launching)} className="rounded-xl p-2.5 text-zinc-500 hover:bg-zinc-100 disabled:opacity-40"><SlidersHorizontal size={16} /></button>
            <textarea
              aria-label="输入问题"
              rows={1}
              maxLength={2000}
              value={text}
              disabled={chat.waiting && !chat.running}
              placeholder={chat.waiting && !chat.running ? "请先完成上面的确认" : "输入经营问题，例如：各渠道客单价"}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                // 输入法拼写中按回车不发送。
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                  e.preventDefault();
                  void ask(text, true);
                }
              }}
              className="field-sizing-content max-h-40 min-h-9 min-w-0 flex-1 resize-none bg-transparent px-2 py-1.5 text-[15px] outline-none"
            />
            {chat.running ? (
              <button key="stop" type="button" aria-label="停止" title={chat.stopping ? "正在停止" : "停止"} disabled={chat.stopping} onClick={chat.stop} className="rounded-xl bg-zinc-900 p-2.5 text-white disabled:opacity-50"><Square size={16} fill="currentColor" /></button>
            ) : (
              <button key="send" type="submit" aria-label="发送" disabled={!text.trim() || blocked} className="rounded-xl bg-blue-600 p-2.5 text-white disabled:bg-zinc-200 disabled:text-zinc-400"><ArrowUp size={16} /></button>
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
          <div role="dialog" aria-modal aria-label={drawer === "sessions" ? "会话列表" : "依据面板"} onClick={(e) => e.stopPropagation()} className={`flex h-full w-[85%] max-w-sm flex-col bg-white ${drawer === "evidence" ? "ml-auto" : ""}`}>
            <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-2">
              <h2 className="text-sm font-semibold">{drawer === "sessions" ? "会话" : "依据"}</h2>
              <button type="button" aria-label="关闭" onClick={() => setDrawer(null)} className={iconButton}><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">{drawer === "sessions" ? sessions : evidence}</div>
          </div>
        </div>
      )}
    </div>
  );
}
