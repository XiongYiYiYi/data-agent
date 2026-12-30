import { Archive, Check, Clock, RotateCcw, X } from "lucide-react";
import { useState } from "react";
import { Link, NavLink } from "react-router";

import { change, money, rangeText, show, tone } from "../attribution/calc";
import { CauseBadge, Panel } from "../attribution/ui";
import { REGIONS, scopeOf } from "../catalog";
import { canRetry, eventTitle, observed, STATUSES, taskFor, titleOf, visible, type Status, type Task } from "./model";
import { Back, Facts, Missing, StatusBadge, Suggest } from "./parts";
import { EffectChart, Result } from "./Result";
import { ACTIONS, between, goalText, kindOf, LAST_DAY, ROOT, sampleText, shortPp, tooLate, windows } from "./rules";
import { button, field, link, primary, useStore } from "./store";

const page = "mx-auto max-w-6xl space-y-5 p-4 sm:p-8";

function Header({ tab }: { tab: "tasks" | "anomalies" }) {
  const { world, account } = useStore();
  const tasks = world.tasks.filter((t) => visible(account, t.story.region));
  const events = world.events.filter((e) => visible(account, e.region));
  const item = ({ isActive }: { isActive: boolean }) => `border-b-2 px-1 pb-2 text-sm ${isActive ? "border-zinc-900 font-medium" : "border-transparent text-zinc-500 hover:text-zinc-900"}`;
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">异常与任务</h1>
          <p className="mt-1 text-sm text-zinc-500">{tab === "tasks" ? "动作按归因原因自动匹配，确认后执行，观察期满自动验证效果。" : "巡检发现的异常。进入详情可查看归因并创建任务。"}范围：{scopeOf(account)}。</p>
        </div>
        <p className="flex items-center gap-1.5 text-sm text-zinc-600"><Clock size={14} aria-hidden />业务日期 <span className="font-medium tabular-nums">{world.today}</span></p>
      </div>
      <nav aria-label="异常与任务" className="flex gap-6 border-b border-zinc-200">
        <NavLink to={ROOT} end className={item}>任务 {tasks.length}</NavLink>
        <NavLink to={`${ROOT}/anomalies`} className={item}>异常 {events.length}</NavLink>
      </nav>
    </>
  );
}

function progress(t: Task, seen: number) {
  const n = ACTIONS[t.kind].days;
  if (t.status === "待确认") return "等待确认";
  if (t.status === "已驳回") return "未执行";
  if (t.status === "执行中") return "已写入干预，等待新数据";
  if (t.status === "待验证") return `已观察 ${seen}/${n} 天`;
  return t.outcome!.net === null ? "缺少判定条件" : `净变化 ${shortPp(t.outcome!.net)}`;
}

export function TaskList() {
  const { world, account } = useStore();
  const [status, setStatus] = useState<Status | "">("");
  const [region, setRegion] = useState("");
  const mine = world.tasks.filter((t) => visible(account, t.story.region) && (!region || t.story.region === region));
  const list = mine.filter((t) => !status || t.status === status);
  const admin = account.role === "admin";
  const chip = (s: Status | "", n: number) => (
    <button key={s} type="button" aria-pressed={status === s} onClick={() => setStatus(s)} className={`rounded-full border px-3 py-1 text-xs whitespace-nowrap ${status === s ? "border-zinc-900 bg-zinc-900 text-white" : "border-zinc-300 bg-white text-zinc-600 hover:bg-zinc-50"}`}>
      {s || "全部"} <span className="tabular-nums opacity-70">{n}</span>
    </button>
  );
  const review = mine.filter((t) => t.status === "已出结果").length;
  return (
    <main className={page}>
      <Header tab="tasks" />
      {admin && review > 0 && status !== "已出结果" && (
        <p className="flex flex-wrap items-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 py-2.5 text-sm text-violet-900">
          <Archive size={15} aria-hidden />有 {review} 个任务等待审核存档。
          <button type="button" className="font-medium underline" onClick={() => setStatus("已出结果")}>只看待审核</button>
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="group" aria-label="按状态筛选" className="flex flex-wrap gap-1.5">
          {chip("", mine.length)}
          {STATUSES.map((s) => chip(s, mine.filter((t) => t.status === s).length))}
        </div>
        {!account.region && (
          <select aria-label="按区域筛选" className={field} value={region} onChange={(e) => setRegion(e.target.value)}>
            <option value="">全部区域</option>{REGIONS.map((r) => <option key={r}>{r}</option>)}
          </select>
        )}
      </div>
      {list.length === 0 ? <p className="py-10 text-center text-sm text-zinc-400">没有符合条件的任务</p> : (
        <div className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
          <div className="hidden gap-x-4 border-b border-zinc-200 bg-zinc-50 px-4 py-2.5 text-xs font-medium text-zinc-500 md:flex">
            <span className="w-14">编号</span><span className="flex-1">任务</span><span className="w-40">状态</span><span className="w-44">进展</span><span className="w-24 text-right">创建日期</span>
          </div>
          <ul aria-label="任务列表">
            {list.map((t) => {
              const a = ACTIONS[t.kind];
              const seen = observed(world, t);
              return (
                <li key={t.id} data-testid="task" className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-zinc-100 px-4 py-3.5 first:border-t-0 hover:bg-zinc-50 md:flex-nowrap">
                  <span className="w-14 font-mono text-xs text-zinc-500">{t.id}</span>
                  <div className="min-w-0 flex-1 basis-56">
                    <Link to={`${ROOT}/tasks/${t.id}`} className={`font-medium ${link}`}>{titleOf(t)}</Link>
                    <p className="mt-0.5 text-xs text-zinc-500">{t.story.cause} · 验证{a.metric} {a.days} 天 · {t.log[0].who}创建</p>
                  </div>
                  <div className="md:w-40"><StatusBadge t={t} /></div>
                  <div className="text-sm text-zinc-600 tabular-nums md:w-44">
                    {progress(t, seen)}
                    {t.status === "待验证" && <div className="mt-1 h-1.5 w-28 rounded-full bg-zinc-100"><div className="h-full rounded-full bg-indigo-500" style={{ width: `${(seen / a.days) * 100}%` }} /></div>}
                  </div>
                  <span className="ml-auto text-xs text-zinc-500 tabular-nums md:w-24 md:text-right">{t.log[0].date}</span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </main>
  );
}

export function EventList() {
  const { world, account } = useStore();
  const events = world.events.filter((e) => visible(account, e.region));
  return (
    <main className={page}>
      <Header tab="anomalies" />
      <p role="status" className="text-xs text-zinc-500">最近巡检：{world.today}（{world.patrol}）· 共 {events.length} 个事件</p>
      <ul aria-label="异常列表" className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
        {events.map((e) => {
          const t = taskFor(world, e);
          const kind = kindOf(e.cause);
          return (
            <li key={e.id} data-testid="event" className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-zinc-100 px-4 py-3.5 first:border-t-0 hover:bg-zinc-50 md:flex-nowrap">
              <div className="min-w-0 flex-1 basis-56">
                <Link to={`${ROOT}/anomalies/${e.id}`} className={`font-medium ${link}`}>{eventTitle(e)}</Link>
                {e.id.startsWith("later") && <span className="ml-2 rounded bg-blue-600 px-1.5 py-0.5 text-xs text-white">新</span>}
                <p className="mt-0.5 text-xs text-zinc-500 tabular-nums">{rangeText(e.from, e.to)} · <span className={tone(e.now - e.base, e.metric)}>{change(e.now, e.base, e.metric)}</span> · 影响 {money(e.impact)}</p>
              </div>
              <div className="md:w-32"><CauseBadge cause={e.cause} /></div>
              <div className="text-sm md:w-64">
                {t ? <Link to={`${ROOT}/tasks/${t.id}`} className="inline-flex items-center gap-2"><span className={`font-mono text-xs ${link}`}>{t.id}</span><StatusBadge t={t} /></Link>
                  : kind ? <Link to={`${ROOT}/anomalies/${e.id}`} className={link}>可创建任务：{ACTIONS[kind].name}</Link>
                  : <span className="text-xs text-zinc-400">不生成任务</span>}
              </div>
            </li>
          );
        })}
      </ul>
    </main>
  );
}

const FLOW: Status[] = ["待确认", "执行中", "待验证", "已出结果", "已存档"];

function Timeline({ t }: { t: Task }) {
  const reached = FLOW.indexOf(t.status);
  const rest = t.status === "已驳回" ? [] : FLOW.slice(reached + 1);
  return (
    <ol aria-label="状态时间线" className="text-sm">
      {t.log.map((e, i) => (
        <li key={i} className="relative border-l-2 border-zinc-800 pb-4 pl-4 last:border-transparent last:pb-0">
          <span className="absolute top-1 -left-[7px] size-3 rounded-full bg-zinc-800 ring-2 ring-white" />
          <div className="flex flex-wrap items-baseline justify-between gap-x-2"><span className="font-medium">{e.status}</span><span className="text-xs text-zinc-400 tabular-nums">{e.date}</span></div>
          <p className="text-xs leading-5 break-words text-zinc-600">{e.who}：{e.note}</p>
        </li>
      ))}
      {rest.map((s) => (
        <li key={s} className="relative border-l-2 border-dashed border-zinc-200 pb-4 pl-4 text-zinc-400 last:border-transparent last:pb-0">
          <span className="absolute top-1 -left-[7px] size-3 rounded-full border-2 border-zinc-300 bg-white" />
          {s}
          {s === "已出结果" && t.start && <span className="ml-2 text-xs">预计 {windows(t.kind, t.start).due}</span>}
          {s === "已存档" && <span className="ml-2 text-xs">需管理员审核</span>}
        </li>
      ))}
    </ol>
  );
}

function Decide({ t }: { t: Task }) {
  const { world, run } = useStore();
  const [mode, setMode] = useState<"" | "confirm" | "reject">("");
  const [note, setNote] = useState("");
  const win = windows(t.kind, world.today);
  const at = { id: t.id, version: t.version };
  const late = tooLate(t.kind, world.today);
  return (
    <Panel title="处理任务" extra={<span className="text-xs text-zinc-400">版本 v{t.version}</span>}>
      {mode === "" && (
        <>
          <p className="text-zinc-600">{late ? `模拟时钟最晚到 ${LAST_DAY}，剩余天数不够观察 ${ACTIONS[t.kind].days} 天，不能再执行。` : `确认后立即写入干预事件，从今天开始观察 ${ACTIONS[t.kind].days} 天。确认或驳回后不能撤回。`}</p>
          <div className="flex gap-2">
            <button type="button" className={primary} disabled={late} onClick={() => setMode("confirm")}><Check size={14} aria-hidden />确认执行</button>
            <button type="button" className={button} onClick={() => setMode("reject")}><X size={14} aria-hidden />驳回</button>
          </div>
        </>
      )}
      {mode === "confirm" && (
        <div role="group" aria-label="确认执行" className="space-y-3">
          <p>将执行：<span className="font-medium">{t.story.plan!.action}</span>。观察期 {rangeText(win.postFrom, win.postTo)}，{win.due} 出结果。</p>
          <div className="flex gap-2">
            <button type="button" className={primary} onClick={() => run({ type: "confirm", ...at })}>立即执行</button>
            <button type="button" className={button} onClick={() => setMode("")}>取消</button>
          </div>
        </div>
      )}
      {mode === "reject" && (
        <div role="group" aria-label="驳回任务" className="space-y-3">
          <label className="block space-y-1"><span className="text-zinc-600">驳回理由（选填）</span>
            <textarea className={`${field} block w-full`} rows={2} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
          <p className="text-xs text-zinc-500">驳回不会产生干预事件，同一对象在这个时间窗内不能再创建任务。</p>
          <div className="flex gap-2">
            <button type="button" className="rounded-lg bg-rose-600 px-3 py-1.5 text-sm text-white hover:bg-rose-700" onClick={() => run({ type: "reject", ...at, note })}>确定驳回</button>
            <button type="button" className={button} onClick={() => setMode("")}>取消</button>
          </div>
        </div>
      )}
    </Panel>
  );
}

function Review({ t }: { t: Task }) {
  const { account, run } = useStore();
  const [note, setNote] = useState("");
  if (t.status === "已存档") return <Panel title="审核意见"><p className="leading-6 break-words text-zinc-700">{t.review}</p></Panel>;
  if (t.status !== "已出结果") return null;
  if (account.role !== "admin") return <p className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500"><Archive size={14} aria-hidden />等待管理员审核存档。</p>;
  return (
    <Panel title="审核存档" extra={<span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员</span>}>
      <label className="block space-y-1"><span className="text-zinc-600">审核意见</span>
        <textarea className={`${field} block w-full`} rows={3} maxLength={300} placeholder="记录对结论的判断和可复用的经验" value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <button type="button" className={primary} disabled={!note.trim()} onClick={() => run({ type: "archive", id: t.id, version: t.version, note })}><Archive size={14} aria-hidden />审核通过并存档</button>
    </Panel>
  );
}

function Retry({ t }: { t: Task }) {
  const { run } = useStore();
  if (t.outcome?.verdict !== "无效") return null;
  return (
    <Panel title="重新分析" extra={<span className="text-xs text-zinc-500">{t.parent ? "不可再次分析" : `已用 ${t.retry ? 1 : 0}/1 次`}</span>}>
      {t.parent ? <p className="text-zinc-600">这个任务来自 <Link className={link} to={`${ROOT}/tasks/${t.parent}`}>{t.parent}</Link> 的重新分析，不能再分析一次。</p>
        : canRetry(t) ? (
          <>
            <p className="text-zinc-600">动作没有见效，可能另有原因。可以排除“{t.story.cause}”，对观察期重新归因一次。</p>
            <button type="button" className={button} onClick={() => run({ type: "retry", id: t.id, version: t.version })}><RotateCcw size={14} aria-hidden />重新分析</button>
          </>
        ) : t.retry && (
          <>
            <div className="flex flex-wrap items-center gap-2"><span className="text-zinc-500">新的主因</span><CauseBadge cause={t.retry.cause} /><span className="text-xs text-zinc-500">{rangeText(t.retry.from, t.retry.to)}</span></div>
            <p className="leading-6 text-zinc-700">{t.retry.evidence}</p>
            <Suggest story={t.retry} source="重新分析" parent={t.id} />
          </>
        )}
    </Panel>
  );
}

function Watching({ t }: { t: Task }) {
  const { world, account } = useStore();
  const a = ACTIONS[t.kind];
  const seen = observed(world, t);
  const win = windows(t.kind, t.start!);
  return (
    <Panel title="观察进度" extra={<span className="text-xs text-zinc-500 tabular-nums">已观察 {seen}/{a.days} 天</span>}>
      <div role="progressbar" aria-label="观察进度" aria-valuenow={seen} aria-valuemax={a.days} className="h-2 rounded-full bg-zinc-100"><div className="h-full rounded-full bg-indigo-500" style={{ width: `${(seen / a.days) * 100}%` }} /></div>
      <p className="text-zinc-600">{t.status === "执行中" ? "干预事件已写入，等待推进时间产生新数据。" : "正在收集干预后的数据。"}还差 {between(world.today, win.due)} 天，{win.due} 自动验证。
        {account.role === "admin" ? <Link className={`ml-1 ${link}`} to={`${ROOT}/clock`}>去推进时间</Link> : "时间由管理员推进。"}</p>
      {seen > 0 && <><EffectChart t={t} days={seen} /><p className="text-xs text-zinc-400">观察期内的走势仅供参考，期满前不下结论。</p></>}
    </Panel>
  );
}

export function TaskDetail({ id }: { id: string }) {
  const { world, account } = useStore();
  const t = world.tasks.find((x) => x.id === id && visible(account, x.story.region));
  const back = <Back to={ROOT}>返回任务列表</Back>;
  if (!t) return <main className={page}>{back}<Missing what="这个任务" /></main>;
  const a = ACTIONS[t.kind];
  const s = t.story;
  const win = windows(t.kind, t.start ?? world.today);
  const event = world.events.find((e) => e.id === s.id);
  return (
    <main className={page}>
      {back}
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">{titleOf(t)}</h1>
        <span className="font-mono text-sm text-zinc-400">{t.id}</span>
        <StatusBadge t={t} />
      </div>
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-5">
          {t.status === "待确认" && <Decide t={t} />}
          {t.status === "已驳回" && <Panel title="驳回理由"><p className="break-words text-zinc-700">{t.log[t.log.length - 1].note}</p></Panel>}
          {(t.status === "执行中" || t.status === "待验证") && <Watching t={t} />}
          {t.outcome && <Result t={t} />}
          <Retry t={t} />
          <Review t={t} />
          <Panel title="任务信息">
            <Facts rows={[
              ["动作", s.plan!.action],
              ["对象", `${s.region} ${s.target}（${a.object}）`],
              ["原因", <CauseBadge cause={s.cause} />],
              ["依据", s.evidence],
              ["异常", <>{rangeText(s.from, s.to)}，{s.metric === "refund_rate" ? "退款率" : "GMV"} {show(s.base, s.metric)} → {show(s.now, s.metric)}</>],
              ["来源", t.parent ? <Link className={link} to={`${ROOT}/tasks/${t.parent}`}>{t.parent} 的重新分析</Link> : event ? <Link className={link} to={`${ROOT}/anomalies/${event.id}`}>{t.source} · {eventTitle(event)}</Link> : t.source],
              ["验证标准", `${goalText(t.kind)}；${sampleText(t.kind)}`],
              ...(t.status === "已驳回" || (!t.start && tooLate(t.kind, world.today)) ? [] : [["观察窗口", `${rangeText(win.postFrom, win.postTo)}${t.start ? "" : "（按今天确认估算）"}`] as [string, string]]),
            ]} />
          </Panel>
        </div>
        <Panel title="状态时间线"><Timeline t={t} /></Panel>
      </div>
    </main>
  );
}
