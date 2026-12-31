import { ChartNoAxesCombined, Check, ChevronDown, ClipboardCheck, MessageSquare, Siren, UserRound } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate, useParams } from "react-router";

import { ADMIN_ACCOUNT, DEMO_ACCOUNTS, scopeOf, type Account } from "../catalog";
import { Anomalies, type Patrol } from "./Anomalies";
import { Chat } from "./Chat";
import { analyze, type Query } from "./data";
import { EvalReport } from "./EvalReport";
import { initialChat, ROOT } from "./session";

const NAV = [
  { to: ROOT, label: "工作台", icon: MessageSquare, end: true },
  { to: `${ROOT}/anomalies`, label: "异常", icon: Siren, end: false },
  { to: `${ROOT}/evals`, label: "评测报告", icon: ClipboardCheck, end: false },
];
const ACCOUNTS = [...DEMO_ACCOUNTS, ADMIN_ACCOUNT];
const KEY = "attr-prototype-account";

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
              <span className="text-xs text-zinc-400">{scopeOf(a)}</span>
              <Check size={14} className={a.id === account.id ? "text-blue-600" : "invisible"} aria-hidden />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function Shell({ account }: { account: Account }) {
  const [chat, setChat] = useState(() => initialChat(account));
  const [patrol, setPatrol] = useState<Patrol>({ at: "2026-12-30 08:00", how: "服务启动时自动运行", running: false });
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const onChat = pathname.replace(/\/$/, "") === ROOT;

  function ask(q: Query) {
    const a = analyze(q, account);
    const id = Date.now();
    setChat((s) => ({ active: id, sessions: [{ id, title: a.question, turns: [{ id, question: a.question, kind: "done", a }] }, ...s.sessions] }));
    void navigate(ROOT);
  }
  const anomalies = (id?: string) => <Anomalies id={id} account={account} patrol={patrol} setPatrol={setPatrol} onAsk={ask} />;

  return (
    <>
      <div className={onChat ? "min-h-0 flex-1" : "hidden"}><Chat account={account} state={chat} setState={setChat} /></div>
      {!onChat && (
        <div key={pathname} data-scroll className="min-h-0 flex-1 overflow-y-auto">
          <Routes>
            <Route path="anomalies" element={anomalies()} />
            <Route path="anomalies/:id" element={<WithId render={anomalies} />} />
            <Route path="evals" element={<EvalReport account={account} />} />
            <Route path="*" element={<Navigate to={ROOT} replace />} />
          </Routes>
        </div>
      )}
    </>
  );
}

function WithId({ render }: { render: (id?: string) => ReactNode }) {
  return render(useParams().id);
}

/** 归因切片的页面原型，全部使用前端假数据。 */
export default function AttributionApp() {
  const [account, setAccount] = useState(() => ACCOUNTS.find((a) => a.id === sessionStorage.getItem(KEY)) ?? ACCOUNTS[0]);
  return (
    <div className="flex h-dvh flex-col bg-zinc-50 text-zinc-900">
      <header className="flex h-13 shrink-0 items-center gap-1 border-b border-zinc-200 bg-white px-2 sm:gap-6 sm:px-4">
        <div className="hidden items-center gap-2 font-semibold whitespace-nowrap sm:flex">
          <span className="rounded-md bg-blue-600 p-1 text-white"><ChartNoAxesCombined size={16} aria-hidden /></span>
          经营分析
        </div>
        <span className="shrink-0 rounded bg-amber-100 px-1.5 py-0.5 text-[11px] text-amber-800 sm:-ml-4">原型</span>
        <nav aria-label="主导航" className="flex shrink-0 sm:gap-1">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => `flex items-center gap-1.5 rounded-md px-1.5 py-1.5 text-sm whitespace-nowrap sm:px-3 ${isActive ? "bg-zinc-100 font-medium" : "text-zinc-500 hover:text-zinc-900"}`}>
              <Icon size={15} className="hidden sm:block" aria-hidden />{label}
            </NavLink>
          ))}
        </nav>
        <AccountMenu account={account} onPick={(a) => { sessionStorage.setItem(KEY, a.id); setAccount(a); }} />
      </header>
      <Shell key={account.id} account={account} />
    </div>
  );
}
