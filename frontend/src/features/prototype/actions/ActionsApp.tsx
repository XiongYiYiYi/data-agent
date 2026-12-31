import { ChartNoAxesCombined, Check, ChevronDown, ClipboardCheck, ClipboardList, FastForward, MessageSquare, UserRound } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation, useParams } from "react-router";

import { ADMIN_ACCOUNT, DEMO_ACCOUNTS, scopeOf, type Account } from "../catalog";
import { ClockPanel } from "./Clock";
import { EvalPage } from "./EvalPage";
import { apply, initialWorld } from "./model";
import { ROOT } from "./rules";
import { Chat, EventDetail } from "./Sources";
import { StoreContext } from "./store";
import { EventList, TaskDetail, TaskList } from "./Tasks";

const NAV = [
  { to: ROOT, label: "异常与任务", short: "任务", icon: ClipboardList },
  { to: `${ROOT}/chat`, label: "工作台", short: "工作台", icon: MessageSquare },
  { to: `${ROOT}/clock`, label: "推进时间", short: "时间", icon: FastForward },
  { to: `${ROOT}/evals`, label: "评测报告", short: "评测", icon: ClipboardCheck },
];
const ACCOUNTS = [...DEMO_ACCOUNTS, ADMIN_ACCOUNT];
const KEY = "actions-prototype-account";

function AccountMenu({ account, onPick }: { account: Account; onPick: (a: Account) => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);
  return (
    <div ref={box} className="relative ml-auto min-w-0 text-sm">
      <button type="button" aria-label={`切换账号，当前为${account.name}`} aria-expanded={open} onClick={() => setOpen(!open)} className="flex max-w-full items-center gap-1.5 rounded-md px-1.5 py-1.5 hover:bg-zinc-100 sm:px-2">
        <UserRound size={16} className="shrink-0 text-zinc-500" aria-hidden />
        <span className="truncate">{account.name}</span>
        <span className="hidden text-xs whitespace-nowrap text-zinc-400 md:inline">{scopeOf(account)}</span>
        <ChevronDown size={14} className="shrink-0 text-zinc-400" aria-hidden />
      </button>
      {open && (
        <div role="group" aria-label="账号菜单" className="absolute top-full right-0 z-30 mt-1 w-64 rounded-xl border border-zinc-200 bg-white p-1.5 shadow-lg">
          <p className="px-2.5 py-1.5 text-xs text-zinc-500">切换演示身份（原型免登录）</p>
          {ACCOUNTS.map((a) => (
            <button key={a.id} type="button" aria-pressed={a.id === account.id} onClick={() => { setOpen(false); onPick(a); }} className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm hover:bg-zinc-100">
              <span className="flex-1">{a.name}</span>
              <span className="text-xs text-zinc-400">{a.role === "admin" ? "可推进时间、审核" : scopeOf(a)}</span>
              <Check size={14} className={a.id === account.id ? "text-blue-600" : "invisible"} aria-hidden />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function WithId({ render }: { render: (id: string) => ReactNode }) {
  return render(useParams().id ?? "");
}

/** 行动闭环的页面原型，全部使用前端假数据。切换身份时保留任务和时钟。 */
export default function ActionsApp() {
  const [account, setAccount] = useState(() => ACCOUNTS.find((a) => a.id === sessionStorage.getItem(KEY)) ?? ACCOUNTS[0]);
  const [world, setWorld] = useState(initialWorld);
  const { pathname } = useLocation();
  const current = NAV.slice(1).find((n) => pathname.startsWith(n.to))?.to ?? ROOT;
  const onChat = current === `${ROOT}/chat`;

  return (
    <StoreContext.Provider value={{ world, account, run: (op) => setWorld((w) => apply(w, account, op)) }}>
      <div className="flex h-dvh flex-col bg-zinc-50 text-zinc-900">
        <header className="flex h-13 shrink-0 items-center gap-1 border-b border-zinc-200 bg-white px-2 sm:gap-6 sm:px-4">
          <div className="hidden items-center gap-2 font-semibold whitespace-nowrap md:flex">
            <span className="rounded-md bg-blue-600 p-1 text-white"><ChartNoAxesCombined size={16} aria-hidden /></span>
            经营分析
          </div>
          <span className="shrink-0 rounded bg-amber-100 px-1.5 py-0.5 text-[11px] text-amber-800 md:-ml-4">原型</span>
          <nav aria-label="主导航" className="flex shrink-0 sm:gap-1">
            {NAV.map(({ to, label, short, icon: Icon }) => (
              <Link key={to} to={to} aria-label={label} aria-current={to === current ? "page" : undefined} className={`flex items-center gap-1.5 rounded-md px-1.5 py-1.5 text-sm whitespace-nowrap sm:px-3 ${to === current ? "bg-zinc-100 font-medium" : "text-zinc-500 hover:text-zinc-900"}`}>
                <Icon size={15} className="hidden md:block" aria-hidden /><span className="sm:hidden">{short}</span><span className="hidden sm:inline">{label}</span>
              </Link>
            ))}
          </nav>
          <AccountMenu account={account} onPick={(a) => { sessionStorage.setItem(KEY, a.id); setAccount(a); }} />
        </header>
        <div key={`${account.id}${pathname}`} data-scroll={onChat ? undefined : true} className={`min-h-0 flex-1 ${onChat ? "" : "overflow-y-auto"}`}>
          <Routes>
            <Route index element={<TaskList />} />
            <Route path="tasks/:id" element={<WithId render={(id) => <TaskDetail id={id} />} />} />
            <Route path="anomalies" element={<EventList />} />
            <Route path="anomalies/:id" element={<WithId render={(id) => <EventDetail id={id} />} />} />
            <Route path="chat" element={<Chat />} />
            <Route path="clock" element={<ClockPanel />} />
            <Route path="evals" element={<EvalPage />} />
            <Route path="*" element={<Navigate to={ROOT} replace />} />
          </Routes>
        </div>
      </div>
    </StoreContext.Provider>
  );
}
