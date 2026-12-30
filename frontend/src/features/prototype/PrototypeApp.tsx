import { BookOpen, ChartNoAxesCombined, History, LogOut, MessageSquare } from "lucide-react";
import { useState } from "react";
import { NavLink, Route, Routes, useLocation } from "react-router";

import { scopeOf, type Account } from "./catalog";
import { LoginPage, MetricsPage, RunsPage } from "./Pages";
import { Workbench } from "./Workbench";

const NAV = [
  { to: "/prototype", label: "工作台", icon: MessageSquare },
  { to: "/prototype/metrics", label: "指标字典", icon: BookOpen },
  { to: "/prototype/runs", label: "执行记录", icon: History },
];

/** 问数切片的页面原型，全部使用前端假数据。 */
export default function PrototypeApp() {
  const [account, setAccount] = useState<Account | null>(null);
  const onWorkbench = useLocation().pathname.replace(/\/$/, "") === "/prototype";
  if (!account) return <LoginPage onLogin={setAccount} />;

  return (
    <div className="flex h-dvh flex-col bg-zinc-50 text-zinc-900">
      <header className="flex h-13 shrink-0 items-center gap-2 border-b border-zinc-200 bg-white px-3 sm:gap-6 sm:px-4">
        <div className="hidden items-center gap-2 font-semibold sm:flex">
          <span className="rounded-md bg-blue-600 p-1 text-white"><ChartNoAxesCombined size={16} /></span>
          经营分析
          <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[11px] font-normal text-amber-800">原型</span>
        </div>
        <nav className="flex gap-1">
          {NAV.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} end className={({ isActive }) => `flex items-center gap-1.5 rounded-md px-2 py-1.5 text-sm whitespace-nowrap sm:px-3 ${isActive ? "bg-zinc-100 font-medium" : "text-zinc-500 hover:text-zinc-900"}`}>
              <Icon size={15} className="hidden sm:block" aria-hidden />{label}
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex min-w-0 items-center gap-2 text-sm">
          <span className="truncate">{account.name}</span>
          <span className="hidden text-xs text-zinc-400 md:inline">{scopeOf(account)}</span>
          <button type="button" aria-label="切换账号" title="切换账号" onClick={() => setAccount(null)} className="rounded-md p-2 text-zinc-500 hover:bg-zinc-100"><LogOut size={16} /></button>
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {/* 切到其他页面时保留工作台，会话不丢失。 */}
        <div className={onWorkbench ? "h-full" : "hidden"}><Workbench account={account} /></div>
        <Routes>
          <Route path="metrics" element={<MetricsPage />} />
          <Route path="runs" element={<RunsPage account={account} />} />
        </Routes>
      </div>
    </div>
  );
}
