import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ChevronRight, Layers, MessageSquare, RefreshCw, TriangleAlert } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import type { AnomalyEvent, AnomalyRule, AnomalySignal, IdentityResponse, PatrolBrief } from "../../api/generated";
import { ApiError, fetchAnomalies, fetchAnomaly, rerunPatrol } from "../../api/workbench";
import { AttrBody, AttrNotice, CauseBadge } from "./AttrCard";
import { CAUSES, change, money, show, timeText, tone, type Attribution } from "./attribution";
import { periodText, reasonText, type Basis } from "./model";

const button = "inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm whitespace-nowrap hover:bg-zinc-50 disabled:opacity-40";
const select = "rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";
const STATE: Record<string, string> = { pending: "待归因", failed: "归因失败", invalid: "复核未通过", insufficient: "数据不足" };

const signalName = (s: AnomalySignal) => `${s.target} ${s.metric === "gmv" ? "GMV" : "退款率"}`;
const leadOf = (e: AnomalyEvent) => e.signals.find((s) => s.lead) ?? e.signals[0];
const busy = (p?: PatrolBrief | null) => p?.status === "queued" || p?.status === "running";
const how = (p: PatrolBrief) => (p.trigger === "auto" ? "服务启动时自动运行" : "管理员手动重跑");
const retry = (count: number, error: unknown) => !(error instanceof ApiError && error.status < 500) && count < 1;

function ruleText(r?: AnomalyRule) {
  if (!r) return "";
  const rate = Number((r.rate * 100).toFixed(2));
  const amount = r.amount >= 10000 ? `${Number((r.amount / 10000).toFixed(2))} 万` : money(r.amount);
  return r.metric === "gmv" ? `降 ≥${rate}% 且 ≥${amount}` : `升 ≥${rate} 个百分点且多退 ≥${amount}`;
}

function Badge({ e }: { e: AnomalyEvent }) {
  return <CauseBadge cause={e.cause} name={e.causeName ?? STATE[e.state] ?? "待归因"} />;
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="min-w-0 space-y-3 rounded-xl border border-zinc-200 bg-white p-4 text-sm sm:p-5">
      <h2 className="font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Failed({ text, onRetry }: { text: string; onRetry: () => void }) {
  return <p role="alert" className="py-10 text-center text-sm text-zinc-600">{text}<button type="button" className="ml-2 underline" onClick={onRetry}>重试</button></p>;
}

const Loading = () => <p className="py-10 text-center text-sm text-zinc-400">正在加载…</p>;

function useList(userId: string) {
  return useQuery({
    queryKey: ["workbench", userId, "anomalies"],
    queryFn: fetchAnomalies,
    retry,
    refetchInterval: ({ state }) => (busy(state.data?.latest) && !state.data?.stalled ? 1500 : false),
  });
}

function SignalTable({ signals, rules, onAsk }: { signals: AnomalySignal[]; rules: AnomalyRule[]; onAsk?: (q: string) => void }) {
  return (
    <div className="overflow-x-auto">
      <table aria-label="触发项" className="w-full text-sm whitespace-nowrap tabular-nums">
        <thead className="text-left text-xs text-zinc-500">
          <tr>{["对象", "规则", "基期", "本期", "变化", "影响金额", ...(onAsk ? [""] : [])].map((h, i) => <th key={i} className={`px-3 py-2 font-medium ${i > 1 ? "text-right" : ""}`}>{h}</th>)}</tr>
        </thead>
        <tbody>
          {signals.map((s) => (
            <tr key={s.id} className="border-t border-zinc-100">
              <td className="px-3 py-2.5 font-medium">{signalName(s)}{onAsk && s.lead && signals.length > 1 && <span className="ml-2 text-xs font-normal text-zinc-400">主触发项</span>}</td>
              <td className="px-3 py-2.5 text-zinc-600">{s.ruleName}<div className="text-xs text-zinc-400">{ruleText(rules.find((r) => r.key === s.rule))}</div></td>
              <td className="px-3 py-2.5 text-right text-zinc-500">{show(s.before, s.metric)}</td>
              <td className="px-3 py-2.5 text-right">{show(s.after, s.metric)}</td>
              <td className={`px-3 py-2.5 text-right ${tone(s.after - s.before, s.metric)}`}>{change(s.after, s.before, s.metric)}</td>
              <td className="px-3 py-2.5 text-right">{s.metric === "gmv" ? "减少" : "多退"} {money(s.impact)}</td>
              {onAsk && <td className="px-3 py-2.5 text-right"><button type="button" aria-label={`在工作台分析${signalName(s)}`} onClick={() => onAsk(s.question)} className="text-xs text-blue-700 hover:underline">单独分析</button></td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EventRow({ e, rules }: { e: AnomalyEvent; rules: AnomalyRule[] }) {
  const [open, setOpen] = useState(false);
  const merged = e.signals.length > 1;
  const lead = leadOf(e);
  return (
    <li data-testid="event" className="border-t border-zinc-100 first:border-t-0">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3.5 hover:bg-zinc-50">
        {merged ? (
          <button type="button" aria-expanded={open} aria-label={`${open ? "收起" : "展开"}${e.title}`} onClick={() => setOpen(!open)} className="rounded p-1 text-zinc-500 hover:bg-zinc-200"><ChevronRight size={16} className={open ? "rotate-90" : ""} /></button>
        ) : <span className="w-6" />}
        <div className="min-w-48 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Link to={`/anomalies/${e.id}`} className="font-medium text-blue-700 hover:underline">{e.title}</Link>
            {merged && <span className="inline-flex items-center gap-1 rounded bg-zinc-100 px-1.5 py-0.5 text-xs text-zinc-600"><Layers size={12} aria-hidden />合并 {e.signals.length} 项</span>}
          </div>
          <p className="mt-0.5 text-xs text-zinc-500">{[...new Set(e.signals.map((s) => s.ruleName))].join(" · ")}</p>
        </div>
        <div className="w-32"><Badge e={e} /></div>
        <div className={`w-32 text-right text-sm font-medium tabular-nums ${tone(lead.after - lead.before, lead.metric)}`}>{change(lead.after, lead.before, lead.metric)}</div>
        <div className="w-28 text-right text-sm tabular-nums">{money(e.impact)}</div>
      </div>
      {open && <div className="border-t border-zinc-100 bg-zinc-50/60 px-4 py-2 sm:pl-12"><SignalTable signals={e.signals} rules={rules} /></div>}
    </li>
  );
}

function List({ identity }: { identity: IdentityResponse }) {
  const [region, setRegion] = useState("");
  const [cause, setCause] = useState("");
  const client = useQueryClient();
  const list = useList(identity.id);
  const rerun = useMutation({ mutationFn: rerunPatrol, onSuccess: () => client.invalidateQueries({ queryKey: ["workbench", identity.id, "anomalies"] }) });
  if (list.isPending) return <Loading />;
  if (!list.data) return <Failed text="异常列表读取失败。" onRetry={() => void list.refetch()} />;
  const { items, rules, last, latest, canRerun, stalled } = list.data;
  const running = rerun.isPending || (busy(latest) && !stalled);
  const events = items.filter((e) => (!region || e.region === region) && (!cause || e.cause === cause));
  const regions = [...new Set([...items.map((e) => e.region), ...(region ? [region] : [])])];
  const window = last ?? latest ?? items[0];

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">异常</h1>
          <p className="mt-1 text-sm text-zinc-500">巡检近 7 天{window && `（${periodText(window)}）`}，只报告变差的指标，同一区域同时触发的合并为一个事件。范围：{identity.scopeLabel}，只读。</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {identity.scope === "all" && (
            <select aria-label="按区域筛选" className={select} value={region} onChange={(e) => setRegion(e.target.value)}>
              <option value="">全部区域</option>{regions.map((r) => <option key={r}>{r}</option>)}
            </select>
          )}
          <select aria-label="按原因筛选" className={select} value={cause} onChange={(e) => setCause(e.target.value)}>
            <option value="">全部原因</option>{Object.entries(CAUSES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          {canRerun && (
            <button type="button" className={button} disabled={running} onClick={() => rerun.mutate()}>
              <RefreshCw size={14} className={running ? "animate-spin" : ""} aria-hidden />{running ? "巡检中…" : stalled ? "继续巡检" : "重新巡检"}
            </button>
          )}
        </div>
      </div>
      {rerun.isError && <p role="alert" className="text-sm text-rose-700">{rerun.error instanceof ApiError ? rerun.error.message : "巡检没有启动，请稍后重试。"}</p>}
      <dl aria-label="巡检规则" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {rules.map((r) => (
          <div key={r.key} className="rounded-xl border border-zinc-200 bg-white px-4 py-3">
            <dt className="text-xs text-zinc-500">{r.name}</dt>
            <dd className="mt-1 text-sm font-medium">{ruleText(r)}</dd>
          </div>
        ))}
      </dl>
      <p role="status" className="text-xs text-zinc-500">
        最近巡检：{last ? `${timeText(last.finishedAt ?? last.createdAt)}（${how(last)}）` : "尚未完成"}
        {busy(latest) && (stalled ? " · 有未完成的巡检，需管理员继续" : " · 正在巡检")}
        {latest?.status === "failed" && ` · ${timeText(latest.finishedAt ?? latest.createdAt)} 的巡检失败`}
        {` · 共 ${events.length} 个事件`}
      </p>
      {events.length === 0 ? <p className="py-10 text-center text-sm text-zinc-400">{items.length ? "没有符合条件的异常" : last ? "本次巡检没有发现异常" : "暂无异常记录"}</p> : (
        <div className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
          <div className="hidden gap-x-4 border-b border-zinc-200 bg-zinc-50 px-4 py-2.5 text-xs font-medium text-zinc-500 md:flex">
            <span className="flex-1 pl-10">事件</span><span className="w-32">主因</span><span className="w-32 text-right">较基期</span><span className="w-28 text-right">影响金额</span>
          </div>
          <ul aria-label="异常列表">{events.map((e) => <EventRow key={e.id} e={e} rules={rules} />)}</ul>
        </div>
      )}
      <p className="text-xs text-zinc-400">合并事件的影响金额取区域级触发项，没有区域级时取最大的一项，避免重复计算。</p>
    </>
  );
}

function Detail({ id, identity, onAsk }: { id: string; identity: IdentityResponse; onAsk: (q: string) => void }) {
  const list = useList(identity.id);
  const detail = useQuery({
    queryKey: ["workbench", identity.id, "anomaly", id],
    queryFn: () => fetchAnomaly(id),
    retry,
    refetchInterval: ({ state }) => (state.data?.event.state === "pending" ? 1500 : false),
  });
  const back = <Link to="/anomalies" className="inline-flex items-center gap-1 text-sm text-zinc-500 hover:text-zinc-900"><ArrowLeft size={14} aria-hidden />返回列表</Link>;
  if (detail.isPending) return <>{back}<Loading /></>;
  if (detail.error instanceof ApiError && detail.error.status === 404) return <>{back}<p role="alert" className="py-10 text-center text-sm text-zinc-600">这个异常不存在，或你无权查看。</p></>;
  if (!detail.data) return <>{back}<Failed text="异常详情读取失败。" onRetry={() => void detail.refetch()} /></>;
  const { event: e, error } = detail.data;
  const a = detail.data.attribution as unknown as Attribution<Basis> | null;
  return (
    <>
      {back}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{e.title}</h1>
          <p className="mt-1 text-sm text-zinc-500">{periodText(e)} · 影响金额 {money(e.impact)}</p>
        </div>
        <button type="button" className={button} onClick={() => onAsk(leadOf(e).question)}><MessageSquare size={14} aria-hidden />在工作台继续分析</button>
      </div>
      <Panel title={e.signals.length > 1 ? `触发项（合并 ${e.signals.length} 项）` : "触发项"}><SignalTable signals={e.signals} rules={list.data?.rules ?? []} onAsk={onAsk} /></Panel>
      <Panel title="归因结果">
        <div className="max-w-3xl space-y-5">
          {a ? <AttrBody a={a} basis={a.basis} text={a.text ?? ""} />
            : e.state === "pending" ? <p className="text-zinc-500">待归因，巡检正在分析这个事件…</p>
            : <AttrNotice icon={TriangleAlert} title="归因失败" tone="border-amber-200 bg-amber-50 text-amber-900"><p>{reasonText(error)}可以在工作台重新分析。</p></AttrNotice>}
        </div>
      </Panel>
    </>
  );
}

export default function Anomalies({ id, identity, onAsk }: { id?: string; identity: IdentityResponse; onAsk: (q: string) => void }) {
  return (
    <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-8">
      {id ? <Detail id={id} identity={identity} onAsk={onAsk} /> : <List identity={identity} />}
    </main>
  );
}
