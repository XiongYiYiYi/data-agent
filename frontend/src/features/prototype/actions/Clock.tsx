import { FastForward, Lock } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { Notice, Panel } from "../attribution/ui";
import { eventTitle, titleOf, used, type Advance } from "./model";
import { StatusBadge } from "./parts";
import { between, LAST_DAY, MAX_STEP, MAX_TOTAL, ROOT, shift, stepError, windows } from "./rules";
import { button, field, link, primary, useStore } from "./store";

function Done({ a }: { a: Advance }) {
  const { world } = useStore();
  const task = (id: string) => world.tasks.find((t) => t.id === id)!;
  const event = world.events.find((e) => e.id === a.found);
  const waiting = a.started.filter((id) => !a.done.includes(id));
  return (
    <ul className="space-y-1.5 text-sm text-zinc-700">
      <li>追加 {a.days} 天模拟数据（{a.from} 至 {shift(a.to, -1)}），已有数据不变。</li>
      <li>自动验证：{a.done.length ? `${a.done.length} 个任务出结果` : "没有到期的任务"}{waiting.length > 0 && `，${waiting.length} 个任务开始观察`}。
        {a.done.map((id) => <span key={id} className="mt-1 flex flex-wrap items-center gap-2"><Link className={link} to={`${ROOT}/tasks/${id}`}>{id} {titleOf(task(id))}</Link><StatusBadge t={task(id)} /></span>)}
      </li>
      <li>自动巡检：{event ? <>新发现 1 个异常 <Link className={link} to={`${ROOT}/anomalies/${event.id}`}>{eventTitle(event)}</Link></> : "没有发现新异常。"}</li>
    </ul>
  );
}

export function ClockPanel() {
  const { world, account, run } = useStore();
  const [text, setText] = useState("7");
  const [asking, setAsking] = useState(false);
  if (account.role !== "admin") {
    return <main className="mx-auto max-w-3xl p-4 sm:p-8"><Notice icon={Lock} title="仅管理员可推进时间" tone="border-violet-200 bg-violet-50 text-violet-950"><p>当前业务日期为 {world.today}。可在右上角切换为管理员体验。</p></Notice></main>;
  }
  const spent = used(world);
  const days = Number(text);
  const error = stepError(days, spent);
  const open = world.tasks.filter((t) => t.start && !t.outcome).map((t) => ({ t, left: between(world.today, windows(t.kind, t.start!).due) })).sort((x, y) => x.left - y.left);
  const due = error ? [] : open.filter((x) => x.left <= days);
  const pick = (v: string) => { setText(v); setAsking(false); };
  const [latest, ...older] = world.advances;

  return (
    <main className="mx-auto max-w-4xl space-y-5 p-4 sm:p-8">
      <div>
        <h1 className="text-xl font-semibold">推进时间</h1>
        <p className="mt-1 text-sm text-zinc-500">向后推进模拟时钟，只追加新数据，不能回退。推进后自动验证到期任务并重新巡检。</p>
      </div>
      <Panel title="模拟时钟" extra={<span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员</span>}>
        <div className="grid gap-4 sm:grid-cols-3">
          <div><div className="text-xs text-zinc-500">当前业务日期</div><div data-testid="today" className="mt-1 text-2xl font-semibold tabular-nums">{world.today}</div></div>
          <div><div className="text-xs text-zinc-500">数据截至</div><div className="mt-1 text-2xl font-semibold text-zinc-500 tabular-nums">{shift(world.today, -1)}</div></div>
          <div>
            <div className="text-xs text-zinc-500">累计推进</div>
            <div className="mt-1 text-2xl font-semibold tabular-nums">{spent}<span className="text-base font-normal text-zinc-400"> / {MAX_TOTAL} 天</span></div>
            <div className="mt-1 h-1.5 rounded-full bg-zinc-100"><div className="h-full rounded-full bg-blue-600" style={{ width: `${(spent / MAX_TOTAL) * 100}%` }} /></div>
          </div>
        </div>
        <div className="space-y-3 border-t border-zinc-100 pt-4">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="days" className="text-zinc-600">推进</label>
            <input id="days" type="number" min={1} max={MAX_STEP} value={text} onChange={(e) => pick(e.target.value)} className={`${field} w-20`} />
            <span className="text-zinc-600">天</span>
            {[1, 3, 7, 14].map((n) => <button key={n} type="button" aria-pressed={days === n} onClick={() => pick(String(n))} className={`rounded-full border px-3 py-1 text-xs ${days === n ? "border-zinc-900 bg-zinc-900 text-white" : "border-zinc-300 text-zinc-600"}`}>{n} 天</button>)}
          </div>
          {error ? <p role="alert" className="text-rose-700">{error}</p> : (
            <p className="text-zinc-600">将推进到 <span className="font-medium text-zinc-900 tabular-nums">{shift(world.today, days)}</span>，{due.length ? `${due.length} 个任务会出结果` : "没有任务到期"}。每次 1–{MAX_STEP} 天，最晚到 {LAST_DAY}。</p>
          )}
          {asking && !error ? (
            <div role="group" aria-label="确认推进" className="flex flex-wrap items-center gap-2 rounded-lg bg-amber-50 p-3 text-amber-900">
              <span className="flex-1">推进后不能回退，所有账号都会看到新数据。</span>
              <button type="button" className={primary} onClick={() => { run({ type: "advance", days, key: `from-${world.today}` }); setAsking(false); }}>确定推进</button>
              <button type="button" className={button} onClick={() => setAsking(false)}>取消</button>
            </div>
          ) : <button type="button" className={primary} disabled={!!error} onClick={() => setAsking(true)}><FastForward size={14} aria-hidden />推进时间</button>}
        </div>
      </Panel>

      {latest && (
        <div role="region" aria-label="本次推进结果" className="space-y-2 rounded-xl border border-blue-200 bg-blue-50/50 p-4">
          <h2 className="text-sm font-semibold">已推进 {latest.days} 天：{latest.from} → {latest.to}</h2>
          <Done a={latest} />
        </div>
      )}

      <Panel title="等待验证的任务">
        {open.length === 0 ? <p className="text-zinc-400">没有进行中的任务。</p> : (
          <ul className="divide-y divide-zinc-100">
            {open.map(({ t, left }) => (
              <li key={t.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                <Link className={`min-w-0 flex-1 basis-48 ${link}`} to={`${ROOT}/tasks/${t.id}`}>{t.id} {titleOf(t)}</Link>
                <StatusBadge t={t} />
                <span className={`w-32 text-right text-xs tabular-nums ${!error && left <= days ? "font-medium text-blue-700" : "text-zinc-500"}`}>{!error && left <= days ? "本次出结果" : `还差 ${left} 天`}</span>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {older.length > 0 && (
        <Panel title="更早的推进记录">
          <ul className="divide-y divide-zinc-100">
            {older.map((a) => <li key={a.key} className="space-y-1 py-3 first:pt-0 last:pb-0"><div className="font-medium tabular-nums">{a.from} → {a.to}（{a.days} 天）</div><Done a={a} /></li>)}
          </ul>
        </Panel>
      )}
    </main>
  );
}
