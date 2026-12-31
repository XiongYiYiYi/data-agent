import { ArrowLeft, ArrowRight, Ban, ClipboardList, Clock, Plus } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, NavLink } from "react-router";

import type { IdentityResponse, Task, TaskCandidate } from "../../api/generated";
import { createTask, type TaskSource } from "../../api/tasks";
import { ApiError } from "../../api/workbench";
import { periodText } from "./model";
import { actionText, button, errorText, estimate, link, primary, shortId, STATUSES, targetOf, taskPath, titleOf, tooLate, useCandidates, useIdempotent, useSaved, useTask, useTasks, VERDICTS } from "./tasks";

export function Panel({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="min-w-0 space-y-3 rounded-xl border border-zinc-200 bg-white p-4 text-sm sm:p-5">
      {extra ? <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="font-semibold">{title}</h2>{extra}</div> : <h2 className="font-semibold">{title}</h2>}
      {children}
    </section>
  );
}

export function Failed({ text, onRetry }: { text: string; onRetry: () => void }) {
  return <p role="alert" className="py-10 text-center text-sm text-zinc-600">{text}<button type="button" className="ml-2 underline" onClick={onRetry}>重试</button></p>;
}

export const Loading = () => <p className="py-10 text-center text-sm text-zinc-400">正在加载…</p>;

export const AdminOnly = () => <span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员</span>;

export function Problem({ error }: { error: unknown }) {
  return error ? <p role="alert" className="text-sm text-rose-700">{errorText(error)}</p> : null;
}

export function StatusBadge({ t }: { t: Task }) {
  const s = STATUSES[t.status];
  const v = t.effect && VERDICTS[t.effect.verdict];
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span data-testid="status" className={`rounded-md px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset ${s.style}`}>{s.name}</span>
      {v && <span data-testid="verdict" className={`rounded-md px-2 py-0.5 text-xs font-medium whitespace-nowrap ${v.style}`}>{v.name}</span>}
    </span>
  );
}

export function Back({ to, children }: { to: string; children: ReactNode }) {
  return <Link to={to} className="inline-flex items-center gap-1 text-sm text-zinc-500 hover:text-zinc-900"><ArrowLeft size={14} aria-hidden />{children}</Link>;
}

export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents"><dt className="text-zinc-500">{k}</dt><dd className="min-w-0 break-words text-zinc-800">{v}</dd></div>
      ))}
    </dl>
  );
}

export function TaskLink({ id, text = "查看任务" }: { id: string; text?: string }) {
  return <Link to={taskPath(id)} className={`inline-flex items-center gap-1 text-sm ${link}`}>{text} {shortId(id)}<ArrowRight size={14} aria-hidden /></Link>;
}

export function LinkedTask({ id, userId }: { id: string; userId: string }) {
  const t = useTask(userId, id).data;
  return <div className="flex flex-wrap items-center gap-2">{t && <StatusBadge t={t} />}<TaskLink id={id} /></div>;
}

const tab = ({ isActive }: { isActive: boolean }) => `border-b-2 px-1 pb-2 text-sm whitespace-nowrap ${isActive ? "border-zinc-900 font-medium" : "border-transparent text-zinc-500 hover:text-zinc-900"}`;

/** 异常、任务和推进时间之间的切换。 */
export function SectionTabs({ identity }: { identity: IdentityResponse }) {
  const list = useTasks(identity.id).data;
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-zinc-200">
      <nav aria-label="异常与任务" className="flex gap-5 sm:gap-6">
        <NavLink to="/anomalies" className={tab}>异常列表</NavLink>
        <NavLink to="/tasks" className={tab}>任务{list && <span className="ml-1 tabular-nums">{list.items.length}</span>}</NavLink>
        {identity.role === "admin" && <NavLink to="/clock" className={tab}>推进时间</NavLink>}
      </nav>
      {list?.today && <p className="flex items-center gap-1.5 pb-2 text-xs text-zinc-600 sm:text-sm"><Clock size={14} aria-hidden />业务日期 <span className="font-medium tabular-nums">{list.today}</span></p>}
    </div>
  );
}

function NoAction({ text }: { text: string }) {
  return <p data-testid="no-action" className="flex items-center gap-2 rounded-lg bg-zinc-100 px-3 py-2 text-xs leading-5 text-zinc-600"><Ban size={14} className="shrink-0" aria-hidden />{text.replace(/。?$/, "。")}</p>;
}

function Candidate({ c, source, userId }: { c: TaskCandidate; source: TaskSource; userId: string }) {
  const [asking, setAsking] = useState(false);
  const { refresh, save } = useSaved(userId);
  const list = useTasks(userId, asking).data;
  const create = useIdempotent(
    `${userId}:${JSON.stringify(source)}:${c.evidenceId}`,
    (evidenceId: string, key) => createTask(source, evidenceId, key),
    (t) => { setAsking(false); return save(t); },
    // 重复创建时读回已有任务。
    (error) => { if (error instanceof ApiError && error.status === 409) return refresh(); },
  );
  const existing = c.existingTaskId;
  const today = list?.today;
  return (
    <section aria-label="建议动作" className="space-y-3 rounded-xl border border-blue-200 bg-blue-50/50 p-3 text-sm sm:p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-60">
          <div className="flex items-center gap-1.5 text-xs font-medium text-blue-800"><ClipboardList size={14} aria-hidden />建议动作 · {c.actionName}</div>
          <p className="mt-1 font-medium">{actionText(c)}</p>
          <p className="mt-0.5 text-xs leading-5 text-zinc-600">验证{c.metricName}，观察 {c.days} 天，{c.goal}为有效。</p>
        </div>
        {existing ? <LinkedTask id={existing} userId={userId} />
          : !asking && !c.problem && <button type="button" className={primary} onClick={() => setAsking(true)}><Plus size={14} aria-hidden />创建任务</button>}
      </div>
      {existing && !create.data && <p className="text-xs text-zinc-500">该对象在这个时间窗已有任务，不能重复创建。</p>}
      {c.problem && <p className="text-xs text-amber-800">暂时不能创建：{c.problem}。</p>}
      {asking && !existing && (
        <div role="group" aria-label="确认创建任务" className="space-y-3 rounded-lg border border-zinc-200 bg-white p-3">
          <p className="font-medium">{titleOf(c)}</p>
          <Facts rows={[
            ["动作", `${c.actionName}（按原因“${c.causeName}”自动匹配）`],
            ["对象", targetOf(c)],
            ["异常时间窗", periodText(c.window)],
            ...(c.onset ? [["异常起点", c.onset] as [string, string]] : []),
            ["验证方式", `${c.goal}；${c.sample}`],
            ...(today ? [["观察窗口", tooLate(c, list) ? `时钟只能再推进 ${list!.remainingDays} 天，不够观察，创建后无法执行` : `今天确认则观察 ${periodText(estimate(today, c.days))}`] as [string, string]] : []),
          ]} />
          <p className="text-xs text-zinc-500">创建后进入“待确认”，确认后才会执行。</p>
          <Problem error={create.error} />
          <div className="flex gap-2">
            <button type="button" className={primary} disabled={create.isPending} onClick={() => create.mutate(c.evidenceId)}>{create.isPending ? "正在创建…" : "确认创建"}</button>
            <button type="button" className={button} disabled={create.isPending} onClick={() => { setAsking(false); create.reset(); }}>取消</button>
          </div>
        </div>
      )}
    </section>
  );
}

/** 创建任务入口。动作由后端按原因匹配，用户不能改。 */
export function Suggest({ source, userId }: { source: TaskSource; userId: string }) {
  const found = useCandidates(userId, source);
  if (found.isPending) return null;
  if (!found.data) {
    if (found.error instanceof ApiError && found.error.status === 401) return null;
  if (found.error instanceof ApiError && found.error.status < 500) return <NoAction text={found.error.message} />;
    return <p className="rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-600">建议动作读取失败。<button type="button" className="underline" onClick={() => void found.refetch()}>重新读取</button></p>;
  }
  if (found.data.problem) return <NoAction text={found.data.problem} />;
  return <>{found.data.items.map((c) => <Candidate key={c.evidenceId} c={c} source={source} userId={userId} />)}</>;
}
