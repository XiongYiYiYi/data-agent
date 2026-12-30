import { ArrowUp, PanelLeft, PanelRight, Plus, SlidersHorizontal, X } from "lucide-react";
import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";

import { CHANNELS, metricOf, REGIONS, scopeOf, type Account, type Region } from "../catalog";
import { AttrCard } from "./AttrCard";
import { BasisPanel } from "./BasisPanel";
import { ATTR_METRICS, DATA_END, DATA_START, MAX_DAYS, rangeError, type AttrMetric } from "./calc";
import { analyze, examples, parse, PRODUCT_NAMES, questionOf, recent, type Channel, type Query } from "./data";
import type { ChatState, Turn } from "./session";

const iconButton = "rounded-md p-2 text-zinc-600 hover:bg-zinc-100";
const field = "w-full min-w-0 rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm disabled:bg-zinc-50 disabled:text-zinc-500";
let nextId = 1000;

function Launcher({ account, onRun, onClose }: { account: Account; onRun: (q: Query) => void; onClose?: () => void }) {
  const [q, setQ] = useState<Query>({ metric: "gmv", ...recent(), region: account.region });
  const error = rangeError(q.start, q.end);
  const set = (patch: Partial<Query>) => setQ({ ...q, ...patch });
  const select = (label: string, value: string | undefined, options: readonly string[], onChange: (v: string | undefined) => void, disabled = false) => (
    <label className="space-y-1 text-xs text-zinc-500">
      <span>{label}</span>
      <select aria-label={label} className={`${field} text-zinc-900`} value={value ?? ""} disabled={disabled} onChange={(e) => onChange(e.target.value || undefined)}>
        {!(disabled && value) && <option value="">全部</option>}
        {options.map((o) => <option key={o}>{o}</option>)}
      </select>
    </label>
  );
  return (
    <form aria-label="发起归因" className="space-y-3 rounded-xl border border-zinc-200 bg-white p-4 shadow-xs" onSubmit={(e) => { e.preventDefault(); if (!error) onRun(q); }}>
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">发起归因</h2>
        {onClose && <button type="button" aria-label="收起" onClick={onClose} className="text-zinc-500"><X size={16} /></button>}
      </div>
      <div role="group" aria-label="指标" className="flex gap-2">
        {ATTR_METRICS.map((m: AttrMetric) => (
          <button key={m} type="button" aria-pressed={q.metric === m} onClick={() => set({ metric: m, product: m === "cvr" ? undefined : q.product })} className="flex-1 rounded-lg border border-zinc-200 py-1.5 text-sm aria-pressed:border-blue-500 aria-pressed:bg-blue-50 aria-pressed:text-blue-700">{metricOf(m).name}</button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-[1fr_1fr_auto]">
        <label className="space-y-1 text-xs text-zinc-500"><span>开始日期</span><input type="date" className={`${field} text-zinc-900`} min={DATA_START} max={DATA_END} value={q.start} onChange={(e) => set({ start: e.target.value })} /></label>
        <label className="space-y-1 text-xs text-zinc-500"><span>结束日期</span><input type="date" className={`${field} text-zinc-900`} min={DATA_START} max={DATA_END} value={q.end} onChange={(e) => set({ end: e.target.value })} /></label>
        <div className="col-span-2 flex items-end gap-1.5 sm:col-span-1">
          {[7, 14].map((n) => <button key={n} type="button" onClick={() => set(recent(n))} className="rounded-lg border border-zinc-200 px-2.5 py-1.5 text-xs text-zinc-600 hover:bg-zinc-50">近 {n} 天</button>)}
        </div>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {select("区域", q.region, REGIONS, (v) => set({ region: v as Region | undefined }), Boolean(account.region))}
        {select("渠道", q.channel, CHANNELS, (v) => set({ channel: v as Channel | undefined }))}
        {select("商品", q.product, PRODUCT_NAMES, (v) => set({ product: v }), q.metric === "cvr")}
      </div>
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-zinc-400">默认近 7 天，最长 {MAX_DAYS} 天。</p>
        <button type="submit" disabled={Boolean(error)} className="shrink-0 rounded-lg bg-blue-600 px-4 py-1.5 text-sm text-white disabled:opacity-40">开始分析</button>
      </div>
    </form>
  );
}

export function Chat({ account, state, setState }: { account: Account; state: ChatState; setState: Dispatch<SetStateAction<ChatState>> }) {
  const [text, setText] = useState("");
  const [drawer, setDrawer] = useState<"sessions" | "evidence" | null>(null);
  const [picked, setPicked] = useState<{ turn: number; evidence?: string } | null>(null);
  const [launching, setLaunching] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  const session = state.sessions.find((s) => s.id === state.active);
  const turns = session?.turns ?? [];
  const running = state.sessions.flatMap((s) => s.turns).find((t) => t.kind === "running");
  const finished = turns.filter((t) => t.kind === "done");
  const focused = finished.find((t) => t.id === picked?.turn) ?? finished.at(-1);
  const demos = examples(account);

  // 模拟分步执行；口径和基期在开始时就已展示。
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(() => {
      const limit = running.a.status === "insufficient" ? 1 : 4;
      const next: Turn = running.done + 1 < limit ? { ...running, done: running.done + 1 } : { id: running.id, question: running.question, kind: "done", a: running.a };
      setState((s) => ({ ...s, sessions: s.sessions.map((x) => ({ ...x, turns: x.turns.map((t) => (t.id === running.id ? next : t)) })) }));
    }, 350);
    return () => clearTimeout(timer);
  }, [running, setState]);

  useEffect(() => {
    if (!drawer) return;
    const close = (e: KeyboardEvent) => { if (e.key === "Escape") setDrawer(null); };
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [drawer]);

  useEffect(() => {
    const box = scroller.current;
    const node = box?.querySelector<HTMLElement>("[data-testid=turn]:last-of-type");
    if (box) box.scrollTop = node && turns.length > 1 ? node.offsetTop - 24 : 0;
  }, [state.active, turns.length]);

  function push(turn: Turn, fresh = false) {
    setPicked(null);
    setLaunching(false);
    setState((s) => {
      if (!fresh && s.active !== null) return { ...s, sessions: s.sessions.map((x) => (x.id === s.active ? { ...x, turns: [...x.turns, turn] } : x)) };
      return { active: turn.id, sessions: [{ id: turn.id, title: turn.question, turns: [turn] }, ...s.sessions] };
    });
  }
  function run(q: Query, question?: string) {
    const a = analyze(q, account, question);
    push({ id: ++nextId, question: a.question, kind: "running", a, done: 0 });
  }
  function demo(q: Query) {
    const a = analyze(q, account);
    const same = state.sessions.find((s) => s.turns.length === 1 && s.turns[0].kind === "done" && JSON.stringify(s.turns[0].a.query) === JSON.stringify(a.query));
    if (same) return open(same.id);
    push({ id: ++nextId, question: a.question, kind: "done", a }, true);
  }
  function ask(raw: string) {
    const question = raw.trim();
    if (!question || running) return;
    setText("");
    const parsed = parse(question, account, finished.at(-1)?.a.query);
    if ("error" in parsed) push({ id: ++nextId, question, kind: parsed.error, text: parsed.text });
    else run(parsed.query, question);
  }
  function open(id: number | null) {
    setDrawer(null);
    setPicked(null);
    setLaunching(false);
    setState((s) => ({ ...s, active: id }));
  }
  function evidence(turn: number, id?: string) {
    setPicked({ turn, evidence: id });
    if (!window.matchMedia("(min-width: 80rem)").matches) setDrawer("evidence");
  }

  const sessions = (
    <div className="flex h-full flex-col gap-3 p-3">
      <button type="button" onClick={() => open(null)} className="flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-zinc-900 py-2 text-sm font-medium text-white hover:bg-zinc-700"><Plus size={16} aria-hidden />新会话</button>
      <div className="px-2 text-xs font-medium text-zinc-400">最近会话</div>
      <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto">
        {state.sessions.map((s) => (
          <li key={s.id}>
            <button type="button" title={s.title} aria-current={s.id === state.active} onClick={() => open(s.id)} className={`w-full truncate rounded-md px-2 py-2 text-left text-sm ${s.id === state.active ? "bg-zinc-200/70 font-medium" : "text-zinc-600 hover:bg-zinc-100"}`}>{s.title}</button>
          </li>
        ))}
      </ul>
    </div>
  );
  const panel = <BasisPanel a={focused?.a} focus={picked?.turn === focused?.id ? picked?.evidence : undefined} />;

  return (
    <div className="flex h-full min-h-0">
      <aside aria-label="会话列表" className="hidden w-60 shrink-0 border-r border-zinc-200 bg-zinc-50 md:block">{sessions}</aside>
      <section aria-label="对话区" className="flex min-w-0 flex-1 flex-col bg-zinc-50/50">
        <div className="flex items-center gap-1 border-b border-zinc-200 bg-white px-2 py-1.5 xl:hidden">
          <button type="button" aria-label="打开会话列表" onClick={() => setDrawer("sessions")} className={`${iconButton} md:hidden`}><PanelLeft size={18} /></button>
          <span className="flex-1 truncate px-2 text-sm font-medium">{session?.title ?? "新会话"}</span>
          <button type="button" aria-label="打开依据面板" onClick={() => setDrawer("evidence")} className={iconButton}><PanelRight size={18} /></button>
        </div>
        <div ref={scroller} data-scroll className="relative min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl space-y-8 px-3 py-5 sm:px-6 sm:py-6">
            {!session && (
              <div className="space-y-4 pt-4 sm:pt-10">
                <h1 className="text-2xl font-semibold tracking-tight">想分析哪项变化？</h1>
                <p className="text-sm text-zinc-500">支持 GMV、转化率和退款率的归因。当前数据范围：{scopeOf(account)}。</p>
                <Launcher account={account} onRun={run} />
                <button type="button" onClick={() => run(demos[0].query)} className="rounded-full border border-zinc-200 bg-white px-3 py-1.5 text-left text-sm text-zinc-700 hover:border-blue-300 hover:bg-blue-50">{questionOf(demos[0].query)}</button>
              </div>
            )}
            {turns.map((t, i) => (
              <AttrCard key={t.id} turn={t} onEvidence={(id) => evidence(t.id, id)} onRetry={t.kind === "done" && i === turns.length - 1 && !running ? () => run({ ...t.a.query, failReview: false }) : undefined} />
            ))}
          </div>
        </div>
        <div className="mx-auto w-full max-w-3xl space-y-2 px-3 pt-2 pb-3 sm:px-6 sm:pb-4">
          {launching && session && <div className="max-h-[60dvh] overflow-y-auto"><Launcher account={account} onRun={run} onClose={() => setLaunching(false)} /></div>}
          <div role="group" aria-label="演示状态" className="flex items-center gap-1.5 overflow-x-auto text-xs whitespace-nowrap">
            <span className="text-zinc-400">演示状态</span>
            {demos.map((d) => (
              <button key={d.label} type="button" disabled={Boolean(running)} onClick={() => demo(d.query)} className="rounded border border-dashed border-zinc-300 px-2 py-0.5 text-zinc-500 hover:text-zinc-900 disabled:opacity-40">{d.label}</button>
            ))}
          </div>
          <form className="flex items-end gap-1 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-blue-500" onSubmit={(e) => { e.preventDefault(); ask(text); }}>
            {session && <button type="button" aria-label="按条件发起归因" title="按条件发起归因" aria-expanded={launching} onClick={() => setLaunching(!launching)} className="rounded-xl p-2.5 text-zinc-500 hover:bg-zinc-100"><SlidersHorizontal size={16} /></button>}
            <textarea
              aria-label="输入问题" rows={1} value={text} placeholder={`例如：${account.region ?? "华东"}近 7 天 GMV 为什么下降`}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                // 输入法拼写中按回车不发送。
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) { e.preventDefault(); ask(text); }
              }}
              className="field-sizing-content max-h-40 min-h-9 min-w-0 flex-1 resize-none bg-transparent px-2 py-1.5 text-[15px] outline-none"
            />
            <button type="submit" aria-label="发送" disabled={!text.trim() || Boolean(running)} className="rounded-xl bg-blue-600 p-2.5 text-white disabled:bg-zinc-200 disabled:text-zinc-400"><ArrowUp size={16} /></button>
          </form>
        </div>
      </section>
      <aside aria-label="依据面板" className="hidden w-80 shrink-0 flex-col border-l border-zinc-200 bg-white xl:flex">
        <h2 className="border-b border-zinc-200 px-4 py-3 text-sm font-semibold">依据</h2>
        <div className="min-h-0 flex-1 overflow-y-auto">{panel}</div>
      </aside>
      {drawer && (
        <div className="fixed inset-0 z-20 flex bg-black/30 xl:hidden" onClick={() => setDrawer(null)}>
          <div role="dialog" aria-modal aria-label={drawer === "sessions" ? "会话列表" : "依据面板"} onClick={(e) => e.stopPropagation()} className={`flex h-full w-[85%] max-w-sm flex-col bg-white ${drawer === "evidence" ? "ml-auto" : ""}`}>
            <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-2">
              <h2 className="text-sm font-semibold">{drawer === "sessions" ? "会话" : "依据"}</h2>
              <button type="button" aria-label="关闭" onClick={() => setDrawer(null)} className={iconButton}><X size={18} /></button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">{drawer === "sessions" ? sessions : panel}</div>
          </div>
        </div>
      )}
    </div>
  );
}
