import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, ChartNoAxesCombined, Check, ChevronDown, ClipboardCheck, History, LogOut, MessageSquare, Siren, UserRound, Wrench } from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, NavLink, useLocation, useMatch, useNavigate, useParams } from "react-router";

import { fetchIdentities, fetchMe, logout, selectIdentity } from "../../api/client";
import type { IdentityResponse } from "../../api/generated";
import { newId } from "./model";
import { Workbench, type Handoff } from "./Workbench";

const Anomalies = lazy(() => import("./Anomalies"));
const Tasks = lazy(() => import("./Tasks"));
const ClockPage = lazy(() => import("./ClockPage"));

/** 顶部导航。 */
const NAV = [
  { to: "/ask", label: "工作台", icon: MessageSquare },
  { to: "/anomalies", label: "异常", icon: Siren },
  { to: "/metrics", label: "指标字典", icon: BookOpen },
  { to: "/runs", label: "执行记录", icon: History },
  { to: "/evals", label: "评测", icon: ClipboardCheck },
];
const IMPROVE = { to: "/improve", label: "改进中心", icon: Wrench };
const navItem = "flex items-center gap-1.5 rounded-md px-1 py-1.5 text-[13px] whitespace-nowrap sm:px-2 sm:text-sm lg:px-3";

function AccountMenu({ identity, onLeave }: { identity: IdentityResponse; onLeave: () => void }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const accounts = useQuery({ queryKey: ["identities"], queryFn: fetchIdentities });

  const change = useMutation({
    mutationFn: async (id: string | null): Promise<IdentityResponse | null> => {
      if (id) return selectIdentity(id);
      await logout();
      return null;
    },
    onSuccess: (next) => {
      setOpen(false);
      // 路由更新可能晚于身份更新，先记下旧会话，避免新身份去读它。
      onLeave();
      void navigate(next ? "/ask" : "/login", { replace: true });
      client.setQueryData(["me"], next);
      client.removeQueries({ predicate: (q) => !["me", "identities"].includes(String(q.queryKey[0])) });
    },
  });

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

  const item = "flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm hover:bg-zinc-100 disabled:opacity-50";
  return (
    <div ref={box} className="relative ml-auto min-w-0 text-sm">
      <button type="button" aria-label={`切换账号，当前为${identity.displayName}`} aria-expanded={open} onClick={() => setOpen(!open)} className="flex max-w-full items-center gap-1.5 rounded-md px-1.5 py-1.5 hover:bg-zinc-100 sm:px-2">
        <UserRound size={16} className="shrink-0 text-zinc-500" aria-hidden />
        <span className="truncate">{identity.displayName}</span>
        <span className="hidden text-xs whitespace-nowrap text-zinc-400 lg:inline">{identity.scopeLabel}</span>
        <ChevronDown size={14} className="shrink-0 text-zinc-400" aria-hidden />
      </button>
      {open && (
        <div role="group" aria-label="账号菜单" className="absolute top-full right-0 z-30 mt-1 w-64 rounded-xl border border-zinc-200 bg-white p-1.5 shadow-lg">
          <p className="px-2.5 py-1.5 text-xs text-zinc-500">当前数据范围：{identity.scopeLabel}</p>
          {(accounts.data ?? []).map((a) => (
            <button key={a.id} type="button" disabled={change.isPending} aria-pressed={a.id === (identity.demoAccount ?? identity.id)} onClick={() => (a.id === (identity.demoAccount ?? identity.id) ? setOpen(false) : change.mutate(a.id))} className={item}>
              <span className="flex-1">{a.displayName}</span>
              <span className="text-xs text-zinc-400">{a.scopeLabel}</span>
              <Check size={14} className={a.id === identity.id ? "text-blue-600" : "invisible"} aria-hidden />
            </button>
          ))}
          {change.isError && <p role="alert" className="px-2.5 py-1.5 text-xs text-rose-700">操作没有成功，请稍后重试。</p>}
          <div className="mt-1 border-t border-zinc-100 pt-1">
            <Link to="/login" className={item}>登录页</Link>
            <button type="button" disabled={change.isPending} onClick={() => change.mutate(null)} className={item}>
              <LogOut size={14} aria-hidden />退出登录
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

type SidePage = "metrics" | "runs" | "evals" | "improve";

export default function WorkbenchApp({ renderPage }: { renderPage: (page: SidePage, identity: IdentityResponse) => ReactNode }) {
  const me = useQuery({ queryKey: ["me"], queryFn: fetchMe, retry: false });
  const { threadId, eventId, taskId } = useParams();
  const onAnomalies = useMatch("/anomalies/:eventId?") !== null;
  const navigate = useNavigate();
  const [handoff, setHandoff] = useState<Handoff | null>(null);
  const [left, setLeft] = useState<string | null>(null);
  const onMetrics = useMatch("/metrics") !== null;
  const { pathname } = useLocation();
  const onRuns = useMatch("/runs/:runId?") !== null;
  const onEvals = useMatch("/evals") !== null;
  const onImprovePath = useMatch("/improve/*") !== null;
  const onImproveRoot = useMatch("/improve") !== null;
  const onImprove = onImprovePath || onImproveRoot;
  const side: SidePage | null = onMetrics ? "metrics" : onRuns ? "runs" : onEvals ? "evals" : onImprove ? "improve" : null;
  // 去看其他页面时保留工作台，回来还是原来的会话。
  const [kept, setKept] = useState<string | null>(null);
  const onTasks = useMatch("/tasks/:taskId?") !== null;
  const onClock = useMatch("/clock") !== null;
  const away = side !== null || onAnomalies || onTasks || onClock;
  if (!away && kept !== (threadId ?? null)) setKept(threadId ?? null);
  if (left && left !== threadId) setLeft(null);
  const current = (away ? kept : threadId) ?? null;
  if (me.isPending) return <p className="p-10 text-center text-sm text-zinc-400">正在加载…</p>;
  if (me.isError && me.data === undefined) {
    return (
      <p role="alert" className="p-10 text-center text-sm text-zinc-600">
        无法连接服务。<button type="button" className="underline" onClick={() => void me.refetch()}>重试</button>
      </p>
    );
  }
  if (!me.data) return <Navigate to="/login" replace />;

  return (
    <div className="flex h-dvh flex-col bg-zinc-50 text-zinc-900">
      <header className="flex h-13 shrink-0 items-center gap-1 border-b border-zinc-200 bg-white px-2 sm:gap-3 sm:px-4 lg:gap-6">
        <div className="hidden items-center gap-2 font-semibold whitespace-nowrap md:flex">
          <span className="rounded-md bg-blue-600 p-1 text-white"><ChartNoAxesCombined size={16} aria-hidden /></span>
          经营分析
        </div>
        <nav aria-label="主导航" className="flex shrink-0 sm:gap-1">
          {[...NAV, ...(me.data.role === "admin" ? [IMPROVE] : [])].map(({ to, label, icon: Icon }) => (
            <NavLink
              key={label}
              to={to === "/ask" && away && kept ? `/ask/${encodeURIComponent(kept)}` : to}
              className={({ isActive }) => `${navItem} ${isActive || (to === "/anomalies" && (onTasks || onClock)) || (to === "/improve" && onImprove) ? "bg-zinc-100 font-medium" : "text-zinc-500 hover:text-zinc-900"}`}
            >
              <Icon size={15} className="hidden md:block" aria-hidden />{label}
            </NavLink>
          ))}
        </nav>
        <AccountMenu
          identity={me.data}
          onLeave={() => {
            setLeft(threadId ?? null);
            setKept(null);
          }}
        />
      </header>
      <div className={away ? "hidden" : "min-h-0 flex-1"}>
        <Workbench key={me.data.id} identity={me.data} threadId={current !== left ? current : null} hidden={away} handoff={handoff} onHandoff={() => setHandoff(null)} />
      </div>
      {onAnomalies && (
        <div key={pathname} className="min-h-0 flex-1 overflow-y-auto">
          <Suspense fallback={null}>
            <Anomalies
              key={me.data.id}
              id={eventId}
              identity={me.data}
              onAsk={(question) => {
                const next = { threadId: newId(), question };
                setHandoff(next);
                void navigate(`/ask/${next.threadId}`);
              }}
            />
          </Suspense>
        </div>
      )}
      {(onTasks || onClock) && (
        <div key={pathname} className="min-h-0 flex-1 overflow-y-auto">
          <Suspense fallback={null}>
            {onClock ? <ClockPage key={me.data.id} identity={me.data} /> : <Tasks key={me.data.id} id={taskId} identity={me.data} />}
          </Suspense>
        </div>
      )}
      {side && <div key={pathname} className="min-h-0 flex-1 overflow-y-auto">{renderPage(side, me.data)}</div>}
    </div>
  );
}
