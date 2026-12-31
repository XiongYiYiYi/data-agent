import { useState } from "react";
import { Link } from "react-router";

import { button, field, link, primary } from "../actions/store";
import { Panel, Segmented } from "../attribution/ui";
import { caseOf, draftsOf, latest, type Case, type Status } from "./model";
import { AnswerBox, Badge, Missing, Page, Sha, Table } from "./parts";
import { causeOf, CAUSES, MAX_FAILURES, ROOT, SOURCES, titleOf, type Cause } from "./rules";
import { useStore } from "./store";

const FILTERS = ["全部", "待标注", "起草中", "转人工", "待开发", "已修复", "已关闭"] as const;
const SRC = ["全部来源", ...SOURCES] as const;

export function CaseList() {
  const { world } = useStore();
  const [status, setStatus] = useState<(typeof FILTERS)[number]>("全部");
  const [source, setSource] = useState<(typeof SRC)[number]>("全部来源");
  const count = (s: Status) => world.cases.filter((c) => c.status === s).length;
  const list = world.cases.filter((c) => (status === "全部" || c.status === status) && (source === "全部来源" || c.source === source));
  return (
    <Page title="失败案例" sub="自动收集点踩、拒答、校验失败和执行出错。无权限和用户主动停止的提问不收集。相同问题合并为一条。">
      <div className="grid grid-cols-4 gap-3">
        {(["待标注", "起草中", "转人工", "待开发"] as const).map((s) => (
          <button key={s} type="button" onClick={() => setStatus(s)} className="rounded-xl border border-zinc-200 bg-white px-4 py-3 text-left hover:border-zinc-400">
            <div className="text-sm text-zinc-500">{s}</div>
            <div className={`mt-0.5 text-2xl font-semibold tabular-nums ${s === "转人工" && count(s) ? "text-rose-700" : ""}`}>{count(s)}</div>
          </button>
        ))}
      </div>
      <div className="flex justify-between gap-3">
        <Segmented label="按状态筛选" options={FILTERS} value={status} onChange={setStatus} />
        <Segmented label="按来源筛选" options={SRC} value={source} onChange={setSource} />
      </div>
      <Table label="失败案例" head={["编号", "来源", "用户提问", "次数", "原因", "状态", "最近出现"]}>
        {list.map((c) => (
          <tr key={c.id} data-testid="case" className="hover:bg-zinc-50">
            <td className="whitespace-nowrap text-zinc-500 tabular-nums">{c.id}</td>
            <td><Badge s={c.source} /></td>
            <td className="w-full max-w-0">
              <Link to={`${ROOT}/cases/${c.id}`} className="block truncate font-medium hover:text-blue-700">{c.question}</Link>
              <div className="truncate text-xs text-zinc-500">{c.who} · {c.feedback ? `反馈：${c.feedback}` : c.before.text}</div>
            </td>
            <td className="tabular-nums">{c.count}</td>
            <td className="whitespace-nowrap text-zinc-600">{c.cause ?? "—"}</td>
            <td><Badge s={c.status} /></td>
            <td className="whitespace-nowrap text-zinc-500 tabular-nums">{c.at}</td>
          </tr>
        ))}
        {!list.length && <tr><td colSpan={7} className="py-10! text-center text-zinc-500">没有符合条件的案例</td></tr>}
      </Table>
    </Page>
  );
}

function LabelForm({ c }: { c: Case }) {
  const { run } = useStore();
  const [cause, setCause] = useState<Cause>();
  const [note, setNote] = useState("");
  const rule = cause && causeOf(cause);
  const needNote = cause === "需要改代码";
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (cause) run({ type: "label", id: c.id, cause, note }); }}>
      <fieldset className="space-y-2">
        <legend className="sr-only">失败原因</legend>
        {CAUSES.map((x) => (
          <label key={x.cause} className={`flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 ${cause === x.cause ? "border-blue-500 bg-blue-50/50" : "border-zinc-200 hover:bg-zinc-50"}`}>
            <input type="radio" name="cause" aria-label={x.cause} checked={cause === x.cause} onChange={() => setCause(x.cause)} />
            <span className="w-24 font-medium">{x.cause}</span>
            <span className="flex-1 text-zinc-500">{x.hint}</span>
            <span className="text-xs text-zinc-500">→ {x.next}</span>
          </label>
        ))}
      </fieldset>
      <label className="block space-y-1">
        <span className="text-zinc-600">{needNote ? "待开发说明（必填）" : "备注（选填）"}</span>
        <textarea rows={2} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} className={`${field} block w-full`} />
      </label>
      <div className="flex items-center gap-3">
        <button type="submit" disabled={!rule || (needNote && !note.trim())} className={primary}>{!rule ? "确认标注" : rule.kind ? "确认并起草变更" : rule.next === "关闭" ? "确认并关闭" : "确认并记为待开发"}</button>
        {rule?.kind && <span className="text-xs text-zinc-500">用户提问作为不可信数据交给模型，模型只输出结构化配置。</span>}
      </div>
    </form>
  );
}

export function CaseDetail({ id }: { id: string }) {
  const { world, run } = useStore();
  const c = caseOf(world, id);
  if (!c) return <Missing to={ROOT} />;
  const drafts = draftsOf(world, id);
  const last = latest(world, id);
  const canRedraft = c.status === "起草中" && last && ["校验未通过", "已驳回"].includes(last.status);
  return (
    <Page back={[ROOT, "失败案例"]} title={c.question} extra={<Badge s={c.status} />}
      sub={<><span>{c.id}</span><Badge s={c.source} /><span>{c.who}</span><span>出现 {c.count} 次</span><span>执行版本 <Sha sha={c.version} /></span></>}>
      <div className="grid grid-cols-[1fr_20rem] items-start gap-5">
        <div className="min-w-0 space-y-5">
          <Panel title="当时的回答">
            <AnswerBox label="系统回答" a={c.before} />
            {c.feedback && <p><span className="text-zinc-500">用户反馈：</span>{c.feedback}</p>}
          </Panel>
          <Panel title="原因标注">
            {c.status === "转人工" && (
              <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-rose-800">
                {c.failures >= MAX_FAILURES ? `回归连续失败 ${MAX_FAILURES} 次，已停止自动起草。` : "对应的变更已回滚。"}请重新判断原因。
              </p>
            )}
            {c.status === "待标注" || c.status === "转人工" ? <LabelForm c={c} /> : (
              <dl className="space-y-1.5">
                <div className="flex gap-3"><dt className="w-16 text-zinc-500">原因</dt><dd className="font-medium">{c.cause}</dd></div>
                <div className="flex gap-3"><dt className="w-16 text-zinc-500">处理方式</dt><dd>{c.cause && causeOf(c.cause).next}</dd></div>
                {c.note && <div className="flex gap-3"><dt className="w-16 shrink-0 text-zinc-500">说明</dt><dd>{c.note}</dd></div>}
              </dl>
            )}
          </Panel>
          {drafts.length > 0 && (
            <Panel title="变更草稿" extra={<span className="text-xs text-zinc-500">连续回归失败 {c.failures}/{MAX_FAILURES}</span>}>
              <ul className="divide-y divide-zinc-100">
                {drafts.map((d) => (
                  <li key={d.id} className="flex items-center gap-3 py-2">
                    <span className="text-zinc-500">{d.id}</span>
                    <Link to={`${ROOT}/drafts/${d.id}`} className={`flex-1 ${link}`}>{titleOf(d.change)}</Link>
                    <Badge s={d.status} />
                  </li>
                ))}
              </ul>
              {canRedraft && (
                <div className="flex gap-2">
                  <button type="button" className={primary} onClick={() => run({ type: "redraft", id })}>重新起草</button>
                  <button type="button" className={button} onClick={() => run({ type: "relabel", id })}>重新标注</button>
                </div>
              )}
            </Panel>
          )}
        </div>
        <Panel title="处理记录">
          <ol className="space-y-3 border-l border-zinc-200 pl-4">
            {c.events.map((e, i) => (
              <li key={i} className="relative before:absolute before:top-1.5 before:-left-[20.5px] before:size-2 before:rounded-full before:bg-zinc-300">
                <div>{e.text}</div><div className="text-xs text-zinc-400 tabular-nums">{e.at}</div>
              </li>
            ))}
          </ol>
        </Panel>
      </div>
    </Page>
  );
}
