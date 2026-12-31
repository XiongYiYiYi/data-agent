import { ChartNoAxesCombined, ClipboardCheck, FilePen, GitPullRequest, History, Inbox, Lock } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation, useParams } from "react-router";

import { field } from "../actions/store";
import { ADMIN_ACCOUNT, DEMO_ACCOUNTS } from "../catalog";
import { CaseDetail, CaseList } from "./Cases";
import { DraftDetail, DraftList } from "./Drafts";
import { EvalPage } from "./EvalPage";
import { apply, head, initialWorld, running } from "./model";
import { Sha } from "./parts";
import { PrDetail, PrList, ReleaseList } from "./Releases";
import { ROOT } from "./rules";
import { StoreContext } from "./store";

const ACCOUNTS = [ADMIN_ACCOUNT, ...DEMO_ACCOUNTS.slice(0, 2)];

function WithId({ render }: { render: (id: string) => ReactNode }) {
  return render(useParams().id ?? "");
}

/** 改进中心的页面原型，全部使用前端假数据。 */
export default function ImproveApp() {
  const [account, setAccount] = useState(ADMIN_ACCOUNT);
  const [world, setWorld] = useState(initialWorld);
  const { pathname } = useLocation();
  const busy = running(world);
  const admin = account.role === "admin";

  // 模拟 PR 和回归的推进。
  useEffect(() => {
    if (!busy) return;
    const t = setTimeout(() => setWorld((w) => apply(w, { type: "tick" })), busy.step === 2 ? 2500 : 800);
    return () => clearTimeout(t);
  }, [busy]);

  const nav = [
    { to: ROOT, label: "失败案例", icon: Inbox, n: world.cases.filter((c) => c.status === "待标注" || c.status === "转人工").length },
    { to: `${ROOT}/drafts`, label: "变更草稿", icon: FilePen, n: world.drafts.filter((d) => d.status === "待审批").length },
    { to: `${ROOT}/prs`, label: "PR 与回归", icon: GitPullRequest, n: busy ? 1 : 0 },
    { to: `${ROOT}/releases`, label: "发布历史", icon: History, n: 0 },
    { to: `${ROOT}/evals`, label: "评测", icon: ClipboardCheck, n: 0 },
  ];
  const current = nav.slice(1).find((n) => pathname.startsWith(n.to))?.to ?? ROOT;

  return (
    <StoreContext.Provider value={{ world, run: (op) => { if (admin) setWorld((w) => apply(w, op)); } }}>
      <div className="flex h-dvh min-w-[1100px] flex-col bg-zinc-50 text-zinc-900">
        <header className="flex h-13 shrink-0 items-center gap-6 border-b border-zinc-200 bg-white px-4">
          <div className="flex items-center gap-2 font-semibold whitespace-nowrap">
            <span className="rounded-md bg-blue-600 p-1 text-white"><ChartNoAxesCombined size={16} aria-hidden /></span>
            经营分析 · 改进中心
          </div>
          <span className="-ml-4 rounded bg-amber-100 px-1.5 py-0.5 text-[11px] text-amber-800">原型</span>
          {admin && (
            <nav aria-label="主导航" className="flex gap-1">
              {nav.map(({ to, label, icon: Icon, n }) => (
                <Link key={to} to={to} aria-label={label} aria-current={to === current ? "page" : undefined} className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm whitespace-nowrap ${to === current ? "bg-zinc-100 font-medium" : "text-zinc-500 hover:text-zinc-900"}`}>
                  <Icon size={15} aria-hidden />{label}{n > 0 && <span className="rounded-full bg-zinc-200 px-1.5 text-xs text-zinc-700 tabular-nums">{n}</span>}
                </Link>
              ))}
            </nav>
          )}
          <div className="ml-auto flex items-center gap-3 text-sm">
            {admin && <span className="text-xs text-zinc-500">当前版本 <Sha sha={head(world)} /></span>}
            <select aria-label="切换演示身份" value={account.id} onChange={(e) => setAccount(ACCOUNTS.find((a) => a.id === e.target.value)!)} className={field}>
              {ACCOUNTS.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </div>
        </header>
        <div key={pathname} data-scroll className="min-h-0 flex-1 overflow-y-auto">
          {admin ? (
            <Routes>
              <Route index element={<CaseList />} />
              <Route path="cases/:id" element={<WithId render={(id) => <CaseDetail id={id} />} />} />
              <Route path="drafts" element={<DraftList />} />
              <Route path="drafts/:id" element={<WithId render={(id) => <DraftDetail id={id} />} />} />
              <Route path="prs" element={<PrList />} />
              <Route path="prs/:id" element={<WithId render={(id) => <PrDetail id={id} />} />} />
              <Route path="releases" element={<ReleaseList />} />
              <Route path="evals" element={<EvalPage />} />
              <Route path="*" element={<Navigate to={ROOT} replace />} />
            </Routes>
          ) : (
            <main className="flex flex-col items-center gap-2 p-24 text-sm text-zinc-500">
              <Lock size={24} aria-hidden />
              <h1 className="text-base font-semibold text-zinc-900">改进中心仅管理员可用</h1>
              <p>你的点踩和未答上的问题会自动收集，由管理员处理。</p>
            </main>
          )}
        </div>
      </div>
    </StoreContext.Provider>
  );
}
