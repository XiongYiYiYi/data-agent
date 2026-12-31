import { FilePen, GitPullRequest, History, Inbox, Lock } from "lucide-react";
import { Link, useLocation, useParams } from "react-router";

import type { IdentityResponse } from "../../api/generated";
import { CaseDetail, CaseList } from "./Cases";
import { DraftDetail, DraftList } from "./Drafts";
import { ROOT } from "./labels";
import { History as ReleaseHistory, ReleaseDetail, ReleaseList } from "./Releases";

const NAV = [
  { to: ROOT, label: "失败案例", icon: Inbox },
  { to: `${ROOT}/drafts`, label: "变更草稿", icon: FilePen },
  { to: `${ROOT}/releases`, label: "发布与回归", icon: GitPullRequest },
  { to: `${ROOT}/history`, label: "发布历史", icon: History },
];

function current(pathname: string) {
  if (pathname.startsWith(`${ROOT}/drafts`)) return `${ROOT}/drafts`;
  if (pathname.startsWith(`${ROOT}/releases`)) return `${ROOT}/releases`;
  if (pathname.startsWith(`${ROOT}/history`)) return `${ROOT}/history`;
  return ROOT;
}

export default function ImproveApp({ identity }: { identity: IdentityResponse }) {
  const { pathname } = useLocation();
  const { caseId, draftId, releaseId } = useParams();
  if (identity.role !== "admin") {
    return (
      <main className="mx-auto max-w-3xl p-8">
        <p role="alert" className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-6 text-sm text-zinc-600">
          <Lock size={16} aria-hidden />改进中心仅管理员可用。当前账号没有权限。
        </p>
      </main>
    );
  }
  const here = current(pathname);
  return (
    <div>
      <nav aria-label="改进中心" className="flex flex-wrap gap-1 border-b border-zinc-200 bg-white px-4 py-2 sm:px-8">
        {NAV.map(({ to, label, icon: Icon }) => (
          <Link key={to} to={to} aria-current={to === here ? "page" : undefined} className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm whitespace-nowrap ${to === here ? "bg-zinc-100 font-medium" : "text-zinc-500 hover:text-zinc-900"}`}>
            <Icon size={15} aria-hidden />{label}
          </Link>
        ))}
      </nav>
      {caseId ? <CaseDetail id={caseId} userId={identity.id} />
        : draftId ? <DraftDetail id={draftId} userId={identity.id} />
        : releaseId ? <ReleaseDetail id={releaseId} userId={identity.id} />
        : pathname.startsWith(`${ROOT}/drafts`) ? <DraftList userId={identity.id} />
        : pathname.startsWith(`${ROOT}/releases`) ? <ReleaseList userId={identity.id} />
        : pathname.startsWith(`${ROOT}/history`) ? <ReleaseHistory userId={identity.id} />
        : <CaseList userId={identity.id} />}
    </div>
  );
}
