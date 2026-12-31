import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FastForward, Lock } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import type { Advance, ClockState, IdentityResponse, PatrolStatus, Task } from "../../api/generated";
import { advanceClock, fetchClock, fetchLatestPatrol } from "../../api/tasks";
import { ApiError } from "../../api/workbench";
import { AttrNotice } from "./AttrCard";
import { addDays } from "./attribution";
import { AdminOnly, Failed, Loading, Panel, Problem, SectionTabs, StatusBadge } from "./TaskParts";
import { between, button, field, link, open, page, primary, retry, shortId, taskPath, tasksKey, titleOf, useIdempotent, useTasks } from "./tasks";

const QUICK = [1, 3, 7, 14];
const running = (p?: PatrolStatus | null) => p?.status === "queued" || p?.status === "running";
const within = (a: Advance, day?: string | null) => !!day && a.fromDate < day && day <= a.toDate;

function stepError(days: number, c: ClockState) {
  if (c.remainingDays === 0) return `已推进到最晚日期 ${c.lastDate}，不能再推进。`;
  if (!Number.isInteger(days) || days < 1 || days > c.maxStep) return `每次可推进 1–${c.maxStep} 天。`;
  if (days > c.remainingDays) return `累计最多推进 ${c.usedDays + c.remainingDays} 天，还剩 ${c.remainingDays} 天。`;
  return "";
}

function Patrol({ a, patrol, latest }: { a: Advance; patrol?: PatrolStatus | null; latest: boolean }) {
  if (!a.patrolJobId) return <>{latest ? "没有完成后续处理，下次推进或服务重启时会补做。" : "未记录巡检。"}</>;
  if (patrol?.jobId !== a.patrolJobId) return <>已登记巡检。</>;
  if (running(patrol)) return <>正在巡检 {patrol.start} 至 {patrol.end}…</>;
  if (patrol.status === "failed") return <>巡检失败，可到<Link className={link} to="/anomalies">异常列表</Link>重新巡检。</>;
  const n = Number(patrol.result?.events ?? 0);
  return n ? <>在 {patrol.start} 至 {patrol.end} 发现 {n} 个异常，<Link className={link} to="/anomalies">查看异常</Link></> : <>在 {patrol.start} 至 {patrol.end} 没有发现异常。</>;
}

function Done({ a, tasks, patrol, latest }: { a: Advance; tasks: Task[]; patrol?: PatrolStatus | null; latest: boolean }) {
  const due = tasks.filter((t) => within(a, t.due));
  const done = due.filter((t) => t.effect);
  const stuck = due.length - done.length;
  const started = tasks.filter((t) => t.post && !within(a, t.due) && within(a, addDays(t.post.start, 1))).length;
  return (
    <ul className="space-y-1.5 text-sm text-zinc-700">
      <li>追加 {a.days} 天模拟数据（{a.fromDate} 至 {addDays(a.toDate, -1)}），已有数据不变。</li>
      <li>
        自动验证：{done.length ? `${done.length} 个任务出结果` : stuck ? "" : "没有到期的任务"}{stuck > 0 && `${done.length ? "，" : ""}${stuck} 个任务验证未完成，稍后重试`}{started > 0 && `，${started} 个任务开始观察`}。
        {done.map((t) => <span key={t.id} className="mt-1 flex flex-wrap items-center gap-2"><Link className={link} to={taskPath(t.id)}>{shortId(t.id)} {titleOf(t)}</Link><StatusBadge t={t} /></span>)}
      </li>
      <li>自动巡检：<Patrol a={a} patrol={patrol} latest={latest} /></li>
    </ul>
  );
}

function Controls({ c, tasks, userId }: { c: ClockState; tasks: Task[]; userId: string }) {
  const client = useQueryClient();
  const [text, setText] = useState(() => String(Math.max(1, Math.min(7, c.remainingDays))));
  const [asking, setAsking] = useState(false);
  const refresh = () => client.invalidateQueries({ queryKey: ["workbench", userId] });
  // 把当前时钟版本算进请求，下一次推进不会沿用旧的幂等键。
  const advance = useIdempotent(
    (input: { days: number; version: number }, key) => advanceClock(input.days, key),
    () => { setAsking(false); void refresh(); },
    () => void refresh(),
  );
  const patrol = useQuery({ queryKey: [...tasksKey(userId), "patrol", c.version], queryFn: fetchLatestPatrol, retry, refetchInterval: ({ state }) => (running(state.data?.patrol) ? 1500 : false) }).data?.patrol;
  const total = c.usedDays + c.remainingDays;
  const days = Number(text);
  const error = stepError(days, c);
  const waiting = tasks.filter((t) => open(t) && t.due).map((t) => ({ t, left: Math.max(0, between(c.today, t.due!)) })).sort((x, y) => x.left - y.left);
  const due = error ? [] : waiting.filter((x) => x.left <= days);
  const pick = (v: string) => { setText(v); setAsking(false); advance.reset(); };
  const [latest, ...older] = c.history;

  return (
    <>
      <Panel title="模拟时钟" extra={<AdminOnly />}>
        <div className="grid gap-4 sm:grid-cols-3">
          <div><div className="text-xs text-zinc-500">当前业务日期</div><div data-testid="today" className="mt-1 text-2xl font-semibold tabular-nums">{c.today}</div></div>
          <div><div className="text-xs text-zinc-500">数据截至</div><div className="mt-1 text-2xl font-semibold text-zinc-500 tabular-nums">{addDays(c.today, -1)}</div></div>
          <div>
            <div className="text-xs text-zinc-500">累计推进</div>
            <div className="mt-1 text-2xl font-semibold tabular-nums">{c.usedDays}<span className="text-base font-normal text-zinc-400"> / {total} 天</span></div>
            <div className="mt-1 h-1.5 rounded-full bg-zinc-100"><div className="h-full rounded-full bg-blue-600" style={{ width: `${(c.usedDays / total) * 100}%` }} /></div>
          </div>
        </div>
        <div className="space-y-3 border-t border-zinc-100 pt-4">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="days" className="text-zinc-600">推进</label>
            <input id="days" type="number" min={1} max={c.maxStep} value={text} disabled={advance.isPending} onChange={(e) => pick(e.target.value)} className={`${field} w-20`} />
            <span className="text-zinc-600">天</span>
            {QUICK.filter((n) => n <= c.maxStep).map((n) => <button key={n} type="button" aria-pressed={days === n} disabled={advance.isPending} onClick={() => pick(String(n))} className={`rounded-full border px-3 py-1 text-xs ${days === n ? "border-zinc-900 bg-zinc-900 text-white" : "border-zinc-300 text-zinc-600"}`}>{n} 天</button>)}
          </div>
          {error ? <p role="alert" className="text-rose-700">{error}</p> : (
            <p className="leading-6 text-zinc-600">将推进到 <span className="font-medium text-zinc-900 tabular-nums">{addDays(c.today, days)}</span>，{due.length ? `${due.length} 个任务会出结果` : "没有任务到期"}。每次 1–{c.maxStep} 天，最晚到 {c.lastDate}。</p>
          )}
          <Problem error={advance.error} />
          {asking && !error ? (
            <div role="group" aria-label="确认推进" className="flex flex-wrap items-center gap-2 rounded-lg bg-amber-50 p-3 text-amber-900">
              <span className="flex-1 basis-56">推进后不能回退，所有账号都会看到新数据。</span>
              <button type="button" className={primary} disabled={advance.isPending} onClick={() => advance.mutate({ days, version: c.version })}>{advance.isPending ? "正在推进…" : "确定推进"}</button>
              <button type="button" className={button} disabled={advance.isPending} onClick={() => setAsking(false)}>取消</button>
            </div>
          ) : <button type="button" className={primary} disabled={!!error} onClick={() => setAsking(true)}><FastForward size={14} aria-hidden />推进时间</button>}
        </div>
      </Panel>

      {latest && (
        <div role="region" aria-label="最近一次推进" className="space-y-2 rounded-xl border border-blue-200 bg-blue-50/50 p-4">
          <h2 className="text-sm font-semibold">最近一次推进 {latest.days} 天：{latest.fromDate} → {latest.toDate}</h2>
          <Done a={latest} tasks={tasks} patrol={patrol} latest />
        </div>
      )}

      <Panel title="等待验证的任务">
        {waiting.length === 0 ? <p className="text-zinc-400">没有进行中的任务。</p> : (
          <ul className="divide-y divide-zinc-100">
            {waiting.map(({ t, left }) => {
              const now = !error && left <= days;
              return (
                <li key={t.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                  <Link className={`min-w-0 flex-1 basis-48 ${link}`} to={taskPath(t.id)}>{shortId(t.id)} {titleOf(t)}</Link>
                  <StatusBadge t={t} />
                  <span className={`w-32 text-right text-xs tabular-nums ${now ? "font-medium text-blue-700" : "text-zinc-500"}`}>{now ? "本次出结果" : `还差 ${left} 天`}</span>
                </li>
              );
            })}
          </ul>
        )}
      </Panel>

      {older.length > 0 && (
        <Panel title="更早的推进记录">
          <ul className="divide-y divide-zinc-100">
            {older.map((a) => <li key={a.id} className="space-y-1 py-3 first:pt-0 last:pb-0"><div className="font-medium tabular-nums">{a.fromDate} → {a.toDate}（{a.days} 天）</div><Done a={a} tasks={tasks} patrol={patrol} latest={false} /></li>)}
          </ul>
        </Panel>
      )}
    </>
  );
}

export default function ClockPage({ identity }: { identity: IdentityResponse }) {
  const admin = identity.role === "admin";
  const clock = useQuery({ queryKey: [...tasksKey(identity.id), "clock"], queryFn: fetchClock, retry, enabled: admin });
  const tasks = useTasks(identity.id);
  const today = tasks.data?.today;
  return (
    <main className={page}>
      <div>
        <h1 className="text-xl font-semibold">异常与任务</h1>
        <p className="mt-1 text-sm text-zinc-500">向后推进模拟时钟，只追加新数据，不能回退。推进后自动验证到期任务并重新巡检。</p>
      </div>
      <SectionTabs identity={identity} />
      <div className="max-w-4xl space-y-5">
        {!admin ? <AttrNotice icon={Lock} title="仅管理员可推进时间" tone="border-violet-200 bg-violet-50 text-violet-950"><p>{today && `当前业务日期为 ${today}。`}任务确认后，需要管理员推进时间才会产生新数据。</p></AttrNotice>
          : clock.isPending || tasks.isPending ? <Loading />
          : clock.error instanceof ApiError && clock.error.status === 409 ? <p role="alert" className="py-10 text-center text-sm text-zinc-600">{clock.error.message}</p>
          : !clock.data || !tasks.data ? <Failed text="时钟读取失败。" onRetry={() => { void clock.refetch(); void tasks.refetch(); }} />
          : <Controls c={clock.data} tasks={tasks.data.items} userId={identity.id} />}
      </div>
    </main>
  );
}
