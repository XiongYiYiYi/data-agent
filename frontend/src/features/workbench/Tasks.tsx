import { useQuery } from "@tanstack/react-query";
import { Archive, Check, RotateCcw, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import type { IdentityResponse, Task, TaskList } from "../../api/generated";
import { fetchTasks, fetchTrend } from "../../api/tasks";
import { ApiError } from "../../api/workbench";
import { CauseBadge, Fold } from "./AttrCard";
import { EffectChart, EffectResult } from "./EffectResult";
import { periodText } from "./model";
import { AdminOnly, Back, Facts, Failed, LinkedTask, Loading, Panel, SectionTabs, StatusBadge, Suggest } from "./TaskParts";
import { actionText, between, button, estimate, field, FLOW, link, observed, open, page, primary, progress, retry, shortId, STATUSES, targetOf, taskPath, tasksKey, titleOf, tooLate, useOperate, useRelogin, useSaved, useTask, useTasks, type Status } from "./tasks";

type Act = ReturnType<typeof useOperate>;
const ALL = Object.keys(STATUSES) as Status[];

function List({ identity }: { identity: IdentityResponse }) {
  const [status, setStatus] = useState<Status | "">("");
  const [region, setRegion] = useState("");
  const query = useTasks(identity.id, true, true);
  const header = (
    <>
      <div>
        <h1 className="text-xl font-semibold">异常与任务</h1>
        <p className="mt-1 text-sm text-zinc-500">动作按归因原因自动匹配，确认后执行，观察期满自动验证效果。范围：{identity.scopeLabel}。</p>
      </div>
      <SectionTabs identity={identity} />
    </>
  );
  if (query.isPending) return <>{header}<Loading /></>;
  if (!query.data) return <>{header}<Failed text="任务列表读取失败。" onRetry={() => void query.refetch()} /></>;
  const { items } = query.data;
  const today = query.data.today ?? "";
  const regions = [...new Set([...items.map((t) => t.region), ...(region ? [region] : [])])];
  const mine = items.filter((t) => !region || t.region === region);
  const list = mine.filter((t) => !status || t.status === status);
  const count = (s: Status) => mine.filter((t) => t.status === s).length;
  const chip = (s: Status | "", n: number) => (
    <button key={s} type="button" aria-pressed={status === s} onClick={() => setStatus(s)} className={`rounded-full border px-3 py-1 text-xs whitespace-nowrap ${status === s ? "border-zinc-900 bg-zinc-900 text-white" : "border-zinc-300 bg-white text-zinc-600 hover:bg-zinc-50"}`}>
      {s ? STATUSES[s].name : "全部"} <span className="tabular-nums opacity-70">{n}</span>
    </button>
  );
  const review = count("done");
  return (
    <>
      {header}
      {identity.role === "admin" && review > 0 && status !== "done" && (
        <p className="flex flex-wrap items-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 py-2.5 text-sm text-violet-900">
          <Archive size={15} aria-hidden />有 {review} 个任务等待审核存档。
          <button type="button" className="font-medium underline" onClick={() => setStatus("done")}>只看待审核</button>
        </p>
      )}
      {items.length === 0 ? (
        <p className="py-10 text-center text-sm leading-6 text-zinc-500">还没有任务。打开<Link to="/anomalies" className={link}>异常详情</Link>，或在<Link to="/ask" className={link}>工作台</Link>完成一次归因，即可创建任务。</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div role="group" aria-label="按状态筛选" className="flex flex-wrap gap-1.5">
              {chip("", mine.length)}
              {ALL.map((s) => chip(s, count(s)))}
            </div>
            {identity.scope === "all" && (
              <select aria-label="按区域筛选" className={field} value={region} onChange={(e) => setRegion(e.target.value)}>
                <option value="">全部区域</option>{regions.map((r) => <option key={r}>{r}</option>)}
              </select>
            )}
          </div>
          {list.length === 0 ? <p className="py-10 text-center text-sm text-zinc-400">没有符合条件的任务</p> : (
            <div className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
              <div className="hidden gap-x-4 border-b border-zinc-200 bg-zinc-50 px-4 py-2.5 text-xs font-medium text-zinc-500 md:flex">
                <span className="w-14">编号</span><span className="flex-1">任务</span><span className="w-40">状态</span><span className="w-44">进展</span><span className="w-24 text-right">创建日期</span>
              </div>
              <ul aria-label="任务列表">
                {list.map((t) => (
                  <li key={t.id} data-testid="task" className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-zinc-100 px-4 py-3.5 first:border-t-0 hover:bg-zinc-50 md:flex-nowrap">
                    <span className="w-14 font-mono text-xs text-zinc-500">{shortId(t.id)}</span>
                    <div className="min-w-0 flex-1 basis-56">
                      <Link to={taskPath(t.id)} className={`font-medium ${link}`}>{titleOf(t)}</Link>
                      <p className="mt-0.5 text-xs text-zinc-500">{t.causeName} · 验证{t.metricName} {t.days} 天 · {t.history[0]?.actor}创建{t.parentId && " · 后续任务"}</p>
                    </div>
                    <div className="md:w-40"><StatusBadge t={t} /></div>
                    <div className="text-sm text-zinc-600 tabular-nums md:w-44">
                      {progress(t, today)}
                      {t.status === "checking" && <div className="mt-1 h-1.5 w-28 rounded-full bg-zinc-100"><div className="h-full rounded-full bg-indigo-500" style={{ width: `${(observed(t, today) / t.days) * 100}%` }} /></div>}
                    </div>
                    <span className="ml-auto text-xs text-zinc-500 tabular-nums md:w-24 md:text-right">{t.history[0]?.day}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </>
  );
}

function Timeline({ t }: { t: Task }) {
  const rest = t.status === "rejected" ? [] : FLOW.slice(FLOW.indexOf(t.status) + 1);
  return (
    <ol aria-label="状态时间线" className="text-sm">
      {t.history.map((e, i) => (
        <li key={i} className="relative border-l-2 border-zinc-800 pb-4 pl-4 last:border-transparent last:pb-0">
          <span className="absolute top-1 -left-[7px] size-3 rounded-full bg-zinc-800 ring-2 ring-white" />
          <div className="flex flex-wrap items-baseline justify-between gap-x-2"><span className="font-medium">{STATUSES[e.status].name}</span><span className="text-xs text-zinc-400 tabular-nums">{e.day}</span></div>
          <p className="text-xs leading-5 break-words text-zinc-600">{e.actor}：{e.note ?? STATUSES[e.status].note}</p>
        </li>
      ))}
      {rest.map((s) => (
        <li key={s} className="relative border-l-2 border-dashed border-zinc-200 pb-4 pl-4 text-zinc-400 last:border-transparent last:pb-0">
          <span className="absolute top-1 -left-[7px] size-3 rounded-full border-2 border-zinc-300 bg-white" />
          {STATUSES[s].name}
          {s === "done" && t.due && <span className="ml-2 text-xs">预计 {t.due}</span>}
          {s === "archived" && <span className="ml-2 text-xs">需管理员审核</span>}
        </li>
      ))}
    </ol>
  );
}

function Decide({ t, list, act, userId }: { t: Task; list: TaskList; act: Act; userId: string }) {
  const [mode, setMode] = useState<"" | "confirm" | "reject">("");
  const [note, setNote] = useState("");
  const [moved, setMoved] = useState(false);
  const [seen, setSeen] = useState("");
  const [checking, setChecking] = useState(false);
  const { refresh } = useSaved(userId);
  const late = tooLate(t, list);
  const win = estimate(seen || list.today || t.window.end, t.days);
  // 推进时钟不改变待确认任务的版本，提交前核对业务日期，避免观察期与所见不同。
  const execute = async () => {
    setChecking(true);
    const now = await fetchTasks().catch(() => null);
    setChecking(false);
    if (now && now.today !== seen) {
      setMoved(true);
      setMode("");
      await refresh();
      return;
    }
    setMoved(false);
    act.mutate({ op: "confirm", version: t.version });
  };
  const cancel = <button type="button" className={button} disabled={act.isPending} onClick={() => { setMode(""); act.reset(); }}>取消</button>;
  return (
    <Panel title="处理任务" extra={<span className="text-xs text-zinc-400">版本 v{t.version}</span>}>
      {moved && <p role="alert" className="text-rose-700">业务日期已变为 {list.today}，请重新确认观察期。</p>}
      {mode === "" && (
        <>
          <p className="text-zinc-600">{late ? `时钟只能再推进 ${list.remainingDays} 天，不够观察 ${t.days} 天，不能再执行。` : `确认后立即写入干预事件，从今天开始观察 ${t.days} 天。确认或驳回后不能撤回。`}</p>
          <div className="flex gap-2">
            <button type="button" className={primary} disabled={late} onClick={() => { setSeen(list.today ?? ""); setMoved(false); setMode("confirm"); }}><Check size={14} aria-hidden />确认执行</button>
            <button type="button" className={button} onClick={() => setMode("reject")}><X size={14} aria-hidden />驳回</button>
          </div>
        </>
      )}
      {mode === "confirm" && (
        <div role="group" aria-label="确认执行" className="space-y-3">
          <p>将执行：<span className="font-medium">{actionText(t)}</span>。观察期 {periodText(win)}，{win.due} 出结果。</p>
          <div className="flex gap-2">
            <button type="button" className={primary} disabled={act.isPending || checking} onClick={() => void execute()}>立即执行</button>
            {cancel}
          </div>
        </div>
      )}
      {mode === "reject" && (
        <div role="group" aria-label="驳回任务" className="space-y-3">
          <label className="block space-y-1"><span className="text-zinc-600">驳回理由（选填）</span>
            <textarea className={`${field} block w-full`} rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
          <p className="text-xs text-zinc-500">驳回不会产生干预事件，同一对象在这个时间窗内不能再创建任务。</p>
          <div className="flex gap-2">
            <button type="button" className="rounded-lg bg-rose-600 px-3 py-1.5 text-sm text-white hover:bg-rose-700 disabled:opacity-40" disabled={act.isPending} onClick={() => act.mutate({ op: "reject", version: t.version, reason: note.trim() || null })}>确定驳回</button>
            {cancel}
          </div>
        </div>
      )}
    </Panel>
  );
}

function Watching({ t, today, ended, identity }: { t: Task; today: string; ended: boolean; identity: IdentityResponse }) {
  const seen = observed(t, today);
  const left = t.due ? Math.max(0, between(today, t.due)) : 0;
  const trend = useQuery({ queryKey: [...tasksKey(identity.id), "trend", t.id, today], queryFn: () => fetchTrend(t.id), retry, enabled: seen > 0 });
  useRelogin(trend.error);
  return (
    <Panel title="观察进度" extra={<span className="text-xs text-zinc-500 tabular-nums">已观察 {seen}/{t.days} 天</span>}>
      <div role="progressbar" aria-label="观察进度" aria-valuenow={seen} aria-valuemin={0} aria-valuemax={t.days} className="h-2 rounded-full bg-zinc-100"><div className="h-full rounded-full bg-indigo-500" style={{ width: `${(seen / t.days) * 100}%` }} /></div>
      <p className="leading-6 text-zinc-600">
        {left === 0 ? `观察期已满，验证尚未完成，${ended ? "服务重启" : "下次推进时间或服务重启"}时会重试。` : `${t.status === "doing" ? "干预事件已写入，等待推进时间产生新数据。" : "正在收集干预后的数据。"}还差 ${left} 天，${t.due} 自动验证。`}
        {identity.role === "admin" ? <Link className={`ml-1 ${link}`} to="/clock">去推进时间</Link> : "时间由管理员推进。"}
      </p>
      {seen > 0 && (trend.data ? <><EffectChart t={t} trend={trend.data} /><p className="text-xs text-zinc-400">观察期内的走势仅供参考，期满前不下结论。</p></>
        : trend.isError ? <Failed text="走势读取失败。" onRetry={() => void trend.refetch()} /> : <Loading />)}
    </Panel>
  );
}

function Retry({ t, userId, act }: { t: Task; userId: string; act: Act }) {
  if (t.effect?.verdict !== "ineffective") return null;
  const again = t.reanalysis;
  const busy = act.isPending && act.variables?.op === "reanalyze";
  return (
    <Panel title="重新分析" extra={<span className="text-xs text-zinc-500">{t.attempt ? "不可再次分析" : `已用 ${again ? 1 : 0}/1 次`}</span>}>
      {t.attempt ? <p className="text-zinc-600">这个任务来自{t.parentId ? <Link className={`mx-1 ${link}`} to={taskPath(t.parentId)}>{shortId(t.parentId)}</Link> : "上一个任务"}的重新分析，不能再分析一次。</p>
        : !again ? (
          <>
            <p className="leading-6 text-zinc-600">动作没有见效，可能另有原因。可以排除“{t.causeName}”，对观察期内{t.region} {t.target}的 GMV 重新归因一次。</p>
            <button type="button" className={button} disabled={act.isPending} onClick={() => act.mutate({ op: "reanalyze", version: t.version })}><RotateCcw size={14} className={busy ? "animate-spin" : ""} aria-hidden />{busy ? "正在分析…" : "重新分析"}</button>
          </>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2"><span className="text-zinc-500">新的主因</span><CauseBadge cause={again.cause ?? "unknown"} name={again.causeName} /><span className="text-xs text-zinc-500">{again.actor} · {again.day}</span></div>
            <p className="leading-6 text-zinc-700">{again.text}</p>
            {again.basis && <p className="text-xs leading-5 text-zinc-500">{again.basis}</p>}
            {t.childId ? <LinkedTask id={t.childId} userId={userId} />
              : again.actionable ? <Suggest source={{ parentId: t.id }} userId={userId} />
              : <p className="rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-600">没有找到可以执行的新动作，不生成后续任务。</p>}
          </>
        )}
    </Panel>
  );
}

function Review({ t, admin, act }: { t: Task; admin: boolean; act: Act }) {
  const [note, setNote] = useState("");
  const last = t.history.at(-1);
  if (t.status === "archived") return <Panel title="审核意见" extra={<span className="text-xs text-zinc-500">{last?.actor} · {last?.day}</span>}><p className="leading-6 break-words whitespace-pre-wrap text-zinc-700">{last?.note}</p></Panel>;
  if (t.status !== "done") return null;
  if (!admin) return <p className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500"><Archive size={14} aria-hidden />等待管理员审核存档。</p>;
  return (
    <Panel title="审核存档" extra={<AdminOnly />}>
      <label className="block space-y-1"><span className="text-zinc-600">审核意见</span>
        <textarea className={`${field} block w-full`} rows={3} maxLength={500} placeholder="记录对结论的判断和可复用的经验" value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <p className="text-xs text-zinc-500">存档后不能修改，也不能改判验证结论。</p>
      <button type="button" className={primary} disabled={!note.trim() || act.isPending} onClick={() => act.mutate({ op: "archive", version: t.version, note: note.trim() })}><Archive size={14} aria-hidden />审核通过并存档</button>
    </Panel>
  );
}

function source(t: Task): ReactNode {
  if (t.parentId) return <Link className={link} to={taskPath(t.parentId)}>任务 {shortId(t.parentId)} 的重新分析</Link>;
  if (t.eventId) return <Link className={link} to={`/anomalies/${encodeURIComponent(t.eventId)}`}>巡检异常</Link>;
  if (t.runId) return <Link className={link} to={`/runs/${encodeURIComponent(t.runId)}`}>工作台归因 · 执行记录</Link>;
  return "工作台归因";
}

function Info({ t, list }: { t: Task; list: TaskList }) {
  const rows: [string, ReactNode][] = [
    ["动作", actionText(t)],
    ["对象", targetOf(t)],
    ["原因", <CauseBadge cause={t.cause} name={t.causeName} />],
  ];
  if (t.evidence || t.basis.facts.length) {
    rows.push(["依据", (
      <div className="space-y-1">
        {t.evidence && <p>{t.evidence}</p>}
        {t.basis.facts.length > 0 && <Fold title="逐项事实"><ul className="space-y-0.5">{t.basis.facts.map(([k, v]) => <li key={k}>{k}：<span className="text-zinc-700">{v}</span></li>)}</ul></Fold>}
      </div>
    )]);
  }
  rows.push(["异常", [periodText(t.window), `起点 ${t.onset}`, [t.basis.scope, t.basis.metric].filter(Boolean).join(" ")].filter(Boolean).join(" · ")]);
  rows.push(["来源", source(t)]);
  rows.push(["验证标准", `${t.metricName}${t.goal}；${t.sample}`]);
  if (t.post) rows.push(["观察窗口", periodText(t.post)]);
  else if (t.status === "pending" && list.today && !tooLate(t, list)) rows.push(["观察窗口", `${periodText(estimate(list.today, t.days))}（按今天确认估算）`]);
  return <Panel title="任务信息"><Facts rows={rows} /></Panel>;
}

function Detail({ id, identity }: { id: string; identity: IdentityResponse }) {
  const query = useTask(identity.id, id, true);
  const list = useTasks(identity.id, true, true);
  const act = useOperate(identity.id, id);
  const back = <Back to="/tasks">返回任务列表</Back>;
  if (query.error instanceof ApiError && query.error.status < 500 && query.error.status !== 401) return <>{back}<p role="alert" className="py-10 text-center text-sm text-zinc-600">这个任务不存在，或你无权查看。</p></>;
  if (query.isPending || list.isPending) return <>{back}<Loading /></>;
  if (!query.data || !list.data) return <>{back}<Failed text="任务详情读取失败。" onRetry={() => { void query.refetch(); void list.refetch(); }} /></>;
  const t = query.data;
  const admin = identity.role === "admin";
  return (
    <>
      {back}
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">{titleOf(t)}</h1>
        <span className="font-mono text-sm text-zinc-400" title={t.id}>{shortId(t.id)}</span>
        <StatusBadge t={t} />
      </div>
      {act.error && <p role="alert" className="rounded-lg bg-rose-50 px-4 py-2.5 text-sm text-rose-800">{act.error instanceof ApiError ? act.error.message : "操作没有成功，请稍后重试。"}</p>}
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-5">
          {t.status === "pending" && <Decide key={t.version} t={t} list={list.data} act={act} userId={identity.id} />}
          {t.status === "rejected" && <Panel title="驳回理由"><p className="break-words whitespace-pre-wrap text-zinc-700">{t.history.at(-1)?.note ?? "未填写理由。"}</p></Panel>}
          {open(t) && <Watching t={t} today={list.data.today ?? ""} ended={list.data.remainingDays === 0} identity={identity} />}
          {t.effect && <EffectResult t={t} e={t.effect} />}
          <Retry t={t} userId={identity.id} act={act} />
          <Review t={t} admin={admin} act={act} />
          <Info t={t} list={list.data} />
        </div>
        <Panel title="状态时间线"><Timeline t={t} /></Panel>
      </div>
    </>
  );
}

export default function Tasks({ id, identity }: { id?: string; identity: IdentityResponse }) {
  return <main className={page}>{id ? <Detail id={id} identity={identity} /> : <List identity={identity} />}</main>;
}
