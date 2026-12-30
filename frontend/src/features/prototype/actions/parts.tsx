import { ArrowLeft, ArrowRight, Ban, ClipboardList, Plus } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import { rangeText } from "../attribution/calc";
import { taskFor, titleOf, type Story, type Task } from "./model";
import { ACTIONS, goalText, kindOf, LAST_DAY, ROOT, sampleText, tooLate, windows } from "./rules";
import { button, link, primary, STATUS_STYLE, useStore, VERDICT_STYLE } from "./store";

export function StatusBadge({ t }: { t: Task }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span data-testid="status" className={`rounded-md px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset ${STATUS_STYLE[t.status]}`}>{t.status}</span>
      {t.outcome && <span data-testid="verdict" className={`rounded-md px-2 py-0.5 text-xs font-medium whitespace-nowrap ${VERDICT_STYLE[t.outcome.verdict]}`}>{t.outcome.verdict}</span>}
    </span>
  );
}

export function Back({ to, children }: { to: string; children: ReactNode }) {
  return <Link to={to} className="inline-flex items-center gap-1 text-sm text-zinc-500 hover:text-zinc-900"><ArrowLeft size={14} aria-hidden />{children}</Link>;
}

export function Missing({ what }: { what: string }) {
  return <p role="alert" className="py-10 text-center text-sm text-zinc-600">{what}不存在，或你无权查看。</p>;
}

export function Facts({ rows, label }: { rows: [string, ReactNode][]; label?: string }) {
  return (
    <dl aria-label={label} className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents"><dt className="text-zinc-500">{k}</dt><dd className="min-w-0 text-zinc-800">{v}</dd></div>
      ))}
    </dl>
  );
}

export function TaskLink({ t }: { t: Task }) {
  return <Link to={`${ROOT}/tasks/${t.id}`} className={`inline-flex items-center gap-1 text-sm ${link}`}>查看任务 {t.id}<ArrowRight size={14} aria-hidden /></Link>;
}

/** 创建任务入口。动作由代码按原因匹配，用户不能改。 */
export function Suggest({ story, source, parent }: { story: Story; source: Task["source"]; parent?: string }) {
  const { world, run } = useStore();
  const [open, setOpen] = useState(false);
  const kind = kindOf(story.cause);
  if (!kind || !story.plan) {
    return <p data-testid="no-action" className="flex items-center gap-2 rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-600"><Ban size={14} className="shrink-0" aria-hidden />“{story.cause}”没有对应的动作，不生成任务。</p>;
  }
  const a = ACTIONS[kind];
  const task = taskFor(world, story);
  const win = windows(kind, world.today);
  return (
    <section aria-label="建议动作" className="space-y-3 rounded-xl border border-blue-200 bg-blue-50/50 p-3 text-sm sm:p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-60">
          <div className="flex items-center gap-1.5 text-xs font-medium text-blue-800"><ClipboardList size={14} aria-hidden />建议动作 · {a.name}</div>
          <p className="mt-1 font-medium">{story.plan.action}</p>
          <p className="mt-0.5 text-xs text-zinc-600">验证{a.metric}，观察 {a.days} 天，{goalText(kind)}为有效。</p>
        </div>
        {task ? (
          <div className="flex flex-wrap items-center gap-2"><StatusBadge t={task} /><TaskLink t={task} /></div>
        ) : !open && <button type="button" className={primary} onClick={() => setOpen(true)}><Plus size={14} aria-hidden />创建任务</button>}
      </div>
      {task && <p className="text-xs text-zinc-500">该对象在这个时间窗已有任务，不能重复创建。</p>}
      {open && !task && (
        <div role="group" aria-label="确认创建任务" className="space-y-3 rounded-lg border border-zinc-200 bg-white p-3">
          <p className="font-medium">{titleOf({ kind, story })}</p>
          <Facts rows={[
            ["动作", `${a.name}（按原因“${story.cause}”自动匹配）`],
            ["对象", `${story.region} ${story.target}（${a.object}）`],
            ["异常时间窗", rangeText(story.from, story.to)],
            ["验证方式", `${goalText(kind)}；${sampleText(kind)}`],
            ["观察窗口", tooLate(kind, world.today) ? `模拟时钟最晚到 ${LAST_DAY}，剩余天数不够观察` : `今天确认则观察 ${rangeText(win.postFrom, win.postTo)}`],
          ]} />
          <p className="text-xs text-zinc-500">创建后进入“待确认”，确认后才会执行。</p>
          <div className="flex gap-2">
            <button type="button" className={primary} onClick={() => { run({ type: "create", story, source, parent }); setOpen(false); }}>确认创建</button>
            <button type="button" className={button} onClick={() => setOpen(false)}>取消</button>
          </div>
        </div>
      )}
    </section>
  );
}
