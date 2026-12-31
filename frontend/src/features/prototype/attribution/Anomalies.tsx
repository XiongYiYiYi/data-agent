import { ArrowLeft, ChevronRight, Layers, MessageSquare, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";

import { REGIONS, scopeOf, type Account } from "../catalog";
import { Basis, Conclusion, Decomposition, EvidenceList, Process } from "./AttrCard";
import { CAUSES, change, money, rangeText, show, tone } from "./calc";
import { analyze, eventsFor, recent, RULES, ruleText, type AnomalyEvent, type Query, type RuleKey, type Signal } from "./data";
import { ROOT } from "./session";
import { CauseBadge, Panel } from "./ui";

const button = "inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm whitespace-nowrap hover:bg-zinc-50 disabled:opacity-40";
const select = "rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";
const window7 = recent();

const signalName = (s: Signal) => `${s.target} ${s.rule === "refund" ? "退款率" : "GMV"}`;
const impactText = (s: Signal) => `${s.rule === "refund" ? "多退" : "减少"} ${money(s.impact)}`;

function SignalTable({ signals, onAsk }: { signals: Signal[]; onAsk?: (q: Query) => void }) {
  return (
    <div className="overflow-x-auto">
      <table aria-label="触发项" className="w-full text-sm whitespace-nowrap tabular-nums">
        <thead className="text-left text-xs text-zinc-500">
          <tr>{["对象", "规则", "基期", "本期", "变化", "影响金额", ...(onAsk ? [""] : [])].map((h, i) => <th key={i} className={`px-3 py-2 font-medium ${i > 1 ? "text-right" : ""}`}>{h}</th>)}</tr>
        </thead>
        <tbody>
          {signals.map((s) => {
            const m = s.query.metric;
            return (
              <tr key={s.id} className="border-t border-zinc-100">
                <td className="px-3 py-2.5 font-medium">{signalName(s)}</td>
                <td className="px-3 py-2.5 text-zinc-600">{RULES[s.rule].label}<div className="text-xs text-zinc-400">{ruleText(s.rule)}</div></td>
                <td className="px-3 py-2.5 text-right text-zinc-500">{show(s.before, m)}</td>
                <td className="px-3 py-2.5 text-right">{show(s.after, m)}</td>
                <td className={`px-3 py-2.5 text-right ${tone(s.after - s.before, m)}`}>{change(s.after, s.before, m)}</td>
                <td className="px-3 py-2.5 text-right">{impactText(s)}</td>
                {onAsk && <td className="px-3 py-2.5 text-right"><button type="button" aria-label={`在工作台分析${signalName(s)}`} onClick={() => onAsk(s.query)} className="text-xs text-blue-700 hover:underline">单独分析</button></td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function EventRow({ e }: { e: AnomalyEvent }) {
  const [open, setOpen] = useState(false);
  const merged = e.signals.length > 1;
  const lead = e.signals.find((s) => s.query === e.query) ?? e.signals[0];
  const m = lead.query.metric;
  return (
    <li data-testid="event" className="border-t border-zinc-100 first:border-t-0">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3.5 hover:bg-zinc-50">
        {merged ? (
          <button type="button" aria-expanded={open} aria-label={`${open ? "收起" : "展开"}${e.title}`} onClick={() => setOpen(!open)} className="rounded p-1 text-zinc-500 hover:bg-zinc-200"><ChevronRight size={16} className={open ? "rotate-90" : ""} /></button>
        ) : <span className="w-6" />}
        <div className="min-w-48 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Link to={`${ROOT}/anomalies/${e.id}`} className="font-medium text-blue-700 hover:underline">{e.title}</Link>
            {merged && <span className="inline-flex items-center gap-1 rounded bg-zinc-100 px-1.5 py-0.5 text-xs text-zinc-600"><Layers size={12} aria-hidden />合并 {e.signals.length} 项</span>}
          </div>
          <p className="mt-0.5 text-xs text-zinc-500">{e.signals.map((s) => RULES[s.rule].label).join(" · ")}</p>
        </div>
        <div className="w-32"><CauseBadge cause={e.cause} /></div>
        <div className={`w-32 text-right text-sm font-medium tabular-nums ${tone(lead.after - lead.before, m)}`}>{change(lead.after, lead.before, m)}</div>
        <div className="w-28 text-right text-sm tabular-nums">{money(e.impact)}</div>
      </div>
      {open && <div className="border-t border-zinc-100 bg-zinc-50/60 px-4 py-2 sm:pl-12"><SignalTable signals={e.signals} /></div>}
    </li>
  );
}

export interface Patrol { at: string; how: string; running: boolean }

function List({ account, patrol, setPatrol }: { account: Account; patrol: Patrol; setPatrol: (p: Patrol) => void }) {
  const [region, setRegion] = useState("");
  const [cause, setCause] = useState("");
  const events = eventsFor(account).filter((e) => (!region || e.region === region) && (!cause || e.cause === cause));
  useEffect(() => {
    if (!patrol.running) return;
    const t = setTimeout(() => setPatrol({ at: "2026-12-30 10:15", how: "管理员手动重跑", running: false }), 800);
    return () => clearTimeout(t);
  }, [patrol.running, setPatrol]);

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">异常</h1>
          <p className="mt-1 text-sm text-zinc-500">巡检近 7 天（{rangeText(window7.start, window7.end)}），只报告变差的指标，同一区域同时触发的合并为一个事件。范围：{scopeOf(account)}，只读。</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {!account.region && (
            <select aria-label="按区域筛选" className={select} value={region} onChange={(e) => setRegion(e.target.value)}>
              <option value="">全部区域</option>{REGIONS.map((r) => <option key={r}>{r}</option>)}
            </select>
          )}
          <select aria-label="按原因筛选" className={select} value={cause} onChange={(e) => setCause(e.target.value)}>
            <option value="">全部原因</option>{CAUSES.map((c) => <option key={c}>{c}</option>)}
          </select>
          {account.role === "admin" && (
            <button type="button" className={button} disabled={patrol.running} onClick={() => setPatrol({ ...patrol, running: true })}>
              <RefreshCw size={14} className={patrol.running ? "animate-spin" : ""} aria-hidden />{patrol.running ? "巡检中…" : "重新巡检"}
            </button>
          )}
        </div>
      </div>
      <dl aria-label="巡检规则" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {(Object.keys(RULES) as RuleKey[]).map((k) => (
          <div key={k} className="rounded-xl border border-zinc-200 bg-white px-4 py-3">
            <dt className="text-xs text-zinc-500">{RULES[k].label}</dt>
            <dd className="mt-1 text-sm font-medium">{ruleText(k)}</dd>
          </div>
        ))}
      </dl>
      <p role="status" className="text-xs text-zinc-500">最近巡检：{patrol.at}（{patrol.how}）· 共 {events.length} 个事件</p>
      {events.length === 0 ? <p className="py-10 text-center text-sm text-zinc-400">没有符合条件的异常</p> : (
        <div className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
          <div className="hidden gap-x-4 border-b border-zinc-200 bg-zinc-50 px-4 py-2.5 text-xs font-medium text-zinc-500 md:flex">
            <span className="flex-1 pl-10">事件</span><span className="w-32">主因</span><span className="w-32 text-right">较基期</span><span className="w-28 text-right">影响金额</span>
          </div>
          <ul aria-label="异常列表">{events.map((e) => <EventRow key={e.id} e={e} />)}</ul>
        </div>
      )}
      <p className="text-xs text-zinc-400">合并事件的影响金额取区域级触发项，没有区域级时取最大的一项，避免重复计算。</p>
    </>
  );
}

function Detail({ id, account, onAsk }: { id: string; account: Account; onAsk: (q: Query) => void }) {
  const e = eventsFor(account).find((x) => x.id === id);
  const back = <Link to={`${ROOT}/anomalies`} className="inline-flex items-center gap-1 text-sm text-zinc-500 hover:text-zinc-900"><ArrowLeft size={14} aria-hidden />返回列表</Link>;
  if (!e) return <>{back}<p role="alert" className="py-10 text-center text-sm text-zinc-600">这个异常不存在，或你无权查看。</p></>;
  const a = analyze(e.query, account);
  return (
    <>
      {back}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold">{e.title}</h1>
        <button type="button" className={button} onClick={() => onAsk(e.query)}><MessageSquare size={14} aria-hidden />在工作台继续分析</button>
      </div>
      <Panel title={e.signals.length > 1 ? `触发项（合并 ${e.signals.length} 项）` : "触发项"}><SignalTable signals={e.signals} onAsk={onAsk} /></Panel>
      <Panel title="归因结果">
        <div className="max-w-3xl space-y-5">
          <Basis a={a} /><Conclusion a={a} /><Decomposition a={a} /><EvidenceList a={a} /><Process a={a} />
        </div>
      </Panel>
    </>
  );
}

export function Anomalies({ id, account, patrol, setPatrol, onAsk }: { id?: string; account: Account; patrol: Patrol; setPatrol: (p: Patrol) => void; onAsk: (q: Query) => void }) {
  return (
    <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-8">
      {id ? <Detail id={id} account={account} onAsk={onAsk} /> : <List account={account} patrol={patrol} setPatrol={setPatrol} />}
    </main>
  );
}
