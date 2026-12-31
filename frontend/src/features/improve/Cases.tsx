import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { getCase, labelCase, listCases, listDrafts, redraftCase, unlabelCase } from "../../api/improve";
import type { FailureCase } from "../../api/generated";
import { ImproveError } from "../../api/improve";
import {
  button,
  CASE_STATUS,
  CAUSES,
  causeName,
  DRAFT_STATUS,
  field,
  KIND,
  link,
  primary,
  ROOT,
  short,
  SOURCE,
  when,
} from "./labels";
import { AnswerBox, Badge, Missing, Page, Panel, Segmented, Sha, Table } from "./parts";

const FILTERS = ["全部", "待标注", "起草中", "转人工", "待开发", "已修复", "已关闭"] as const;
const STATUS_KEY = Object.fromEntries(Object.entries(CASE_STATUS).map(([k, v]) => [v, k])) as Record<string, FailureCase["status"]>;
const SOURCES = ["全部来源", "点踩", "拒答", "校验失败", "执行出错"] as const;
const SOURCE_KEY = Object.fromEntries(Object.entries(SOURCE).map(([k, v]) => [v, k])) as Record<string, FailureCase["source"]>;

export function CaseList({ userId }: { userId: string }) {
  const [status, setStatus] = useState<(typeof FILTERS)[number]>("全部");
  const [source, setSource] = useState<(typeof SOURCES)[number]>("全部来源");
  const query = useQuery({
    queryKey: ["improve", userId, "cases", status, source],
    queryFn: () => listCases(status === "全部" ? "" : STATUS_KEY[status], source === "全部来源" ? "" : SOURCE_KEY[source]),
    retry: 1,
  });
  const data = query.data;
  const count = (s: FailureCase["status"]) => data?.counts[s] ?? 0;
  return (
    <Page title="失败案例" sub="自动收集点踩、拒答、校验失败和执行出错。无权限和用户主动停止的提问不收集。相同问题合并为一条。">
      {query.isPending && <p className="py-10 text-center text-sm text-zinc-400">正在读取案例…</p>}
      {query.isError && <p role="alert" className="py-10 text-center text-sm text-rose-700">案例读取失败。<button type="button" className="underline" onClick={() => void query.refetch()}>重试</button></p>}
      {data && (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {(["待标注", "起草中", "转人工", "待开发"] as const).map((s) => (
              <button key={s} type="button" onClick={() => setStatus(s)} className="rounded-xl border border-zinc-200 bg-white px-4 py-3 text-left hover:border-zinc-400">
                <div className="text-sm text-zinc-500">{s}</div>
                <div className={`mt-0.5 text-2xl font-semibold tabular-nums ${s === "转人工" && count(STATUS_KEY[s]) ? "text-rose-700" : ""}`}>{count(STATUS_KEY[s])}</div>
              </button>
            ))}
          </div>
          <div className="flex flex-wrap justify-between gap-3">
            <Segmented label="按状态筛选" options={FILTERS} value={status} onChange={setStatus} />
            <Segmented label="按来源筛选" options={SOURCES} value={source} onChange={setSource} />
          </div>
          <Table label="失败案例" head={["编号", "来源", "用户提问", "次数", "原因", "状态", "最近出现"]}>
            {data.items.map((c) => (
              <tr key={c.caseId} data-testid="case" className="hover:bg-zinc-50">
                <td className="whitespace-nowrap font-mono text-xs text-zinc-500">{short(c.caseId)}</td>
                <td><Badge s={SOURCE[c.source]} /></td>
                <td className="w-full max-w-0">
                  <Link to={`${ROOT}/cases/${c.caseId}`} className="block truncate font-medium hover:text-blue-700">{c.question}</Link>
                  <div className="truncate text-xs text-zinc-500">{c.userId} · {c.feedback ? `反馈：${c.feedback}` : c.answer}</div>
                </td>
                <td className="tabular-nums">{c.occurrences}</td>
                <td className="whitespace-nowrap text-zinc-600">{causeName(c.cause) ?? "—"}</td>
                <td><Badge s={CASE_STATUS[c.status]} /></td>
                <td className="whitespace-nowrap text-zinc-500 tabular-nums">{when(c.lastSeenAt)}</td>
              </tr>
            ))}
            {!data.items.length && <tr><td colSpan={7} className="py-10! text-center text-zinc-500">没有符合条件的案例</td></tr>}
          </Table>
        </>
      )}
    </Page>
  );
}

function LabelForm({ item, userId }: { item: FailureCase; userId: string }) {
  const client = useQueryClient();
  const [cause, setCause] = useState<FailureCase["cause"]>();
  const [note, setNote] = useState("");
  const rule = CAUSES.find((c) => c.cause === cause);
  const needNote = cause === "needs_code";
  const save = useMutation({
    mutationFn: () => labelCase(item.caseId, { cause: cause!, note: note.trim() || null }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["improve", userId] }),
  });
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (cause) save.mutate(); }}>
      <fieldset className="space-y-2" disabled={save.isPending}>
        <legend className="sr-only">失败原因</legend>
        {CAUSES.map((x) => (
          <label key={x.cause} className={`flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 ${cause === x.cause ? "border-blue-500 bg-blue-50/50" : "border-zinc-200 hover:bg-zinc-50"}`}>
            <input type="radio" name="cause" aria-label={x.name} checked={cause === x.cause} onChange={() => setCause(x.cause)} />
            <span className="w-24 font-medium">{x.name}</span>
            <span className="flex-1 text-zinc-500">{x.hint}</span>
            <span className="text-xs text-zinc-500">→ {x.next}</span>
          </label>
        ))}
      </fieldset>
      <label className="block space-y-1">
        <span className="text-zinc-600">{needNote ? "待开发说明（必填）" : "备注（选填）"}</span>
        <textarea rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} className={`${field} block w-full`} />
      </label>
      <div className="flex items-center gap-3">
        <button type="submit" disabled={!rule || (needNote && !note.trim()) || save.isPending} className={primary}>
          {save.isPending ? "正在起草…" : !rule ? "确认标注" : rule.kind ? "确认并起草变更" : rule.next === "关闭" ? "确认并关闭" : "确认并记为待开发"}
        </button>
        {rule?.kind && <span className="text-xs text-zinc-500">用户提问作为不可信数据交给模型，模型只输出结构化配置。</span>}
      </div>
      {save.error && <p role="alert" className="text-rose-700">{save.error instanceof ImproveError ? save.error.message : "标注没有成功。"}</p>}
    </form>
  );
}

export function CaseDetail({ id, userId }: { id: string; userId: string }) {
  const client = useQueryClient();
  const go = useNavigate();
  const item = useQuery({ queryKey: ["improve", userId, "case", id], queryFn: () => getCase(id), retry: 1 });
  const drafts = useQuery({ queryKey: ["improve", userId, "drafts", id], queryFn: () => listDrafts(id), retry: 1 });
  const c = item.data;
  const again = useMutation({
    mutationFn: () => redraftCase(id),
    onSuccess: (d) => {
      void client.invalidateQueries({ queryKey: ["improve", userId] });
      if (d) go(`${ROOT}/drafts/${d.draftId}`);
    },
  });
  const undo = useMutation({
    mutationFn: () => unlabelCase(id),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["improve", userId] }),
  });
  if (item.isPending) return <p className="p-10 text-center text-sm text-zinc-400">正在读取案例…</p>;
  if (item.error instanceof ImproveError && item.error.status === 404) return <Missing to={ROOT} />;
  if (!c) return <p role="alert" className="p-10 text-center text-sm text-rose-700">案例读取失败。</p>;
  const list = drafts.data?.items ?? [];
  const last = list[0];
  const idle = c.status === "drafting" && last && ["invalid", "rejected", "failed", "reverted"].includes(last.status);
  return (
    <Page back={[ROOT, "失败案例"]} title={c.question} extra={<Badge s={CASE_STATUS[c.status]} />}
      sub={<><span className="font-mono text-xs">{short(c.caseId)}</span><Badge s={SOURCE[c.source]} /><span>{c.userId}</span><span>出现 {c.occurrences} 次</span><span>执行版本 <Sha sha={c.version || "—"} /></span></>}>
      <div className="grid items-start gap-5 lg:grid-cols-[1fr_20rem]">
        <div className="min-w-0 space-y-5">
          <Panel title="当时的回答">
            <AnswerBox label="系统回答" result={{ status: c.intent ?? c.source, intent: c.intent, text: c.answer, query: c.query, preset: null, columns: [], rows: [], today: null }} />
            {c.reason && <p className="text-zinc-600">原因：{c.reason}</p>}
            {c.feedback && <p><span className="text-zinc-500">用户反馈：</span>{c.feedback}</p>}
          </Panel>
          <Panel title="原因标注">
            {c.status === "manual" && (
              <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-rose-800">
                {c.failCount >= 2 ? "回归连续失败 2 次，已停止自动起草。" : "对应的变更已回滚。"}请重新判断原因。
              </p>
            )}
            {c.status === "pending" || c.status === "manual" ? <LabelForm item={c} userId={userId} /> : (
              <dl className="space-y-1.5">
                <div className="flex gap-3"><dt className="w-16 text-zinc-500">原因</dt><dd className="font-medium">{causeName(c.cause) ?? "—"}</dd></div>
                <div className="flex gap-3"><dt className="w-16 text-zinc-500">处理方式</dt><dd>{CAUSES.find((x) => x.cause === c.cause)?.next ?? "—"}</dd></div>
                {c.note && <div className="flex gap-3"><dt className="w-16 shrink-0 text-zinc-500">说明</dt><dd>{c.note}</dd></div>}
              </dl>
            )}
          </Panel>
          {list.length > 0 && (
            <Panel title="变更草稿" extra={<span className="text-xs text-zinc-500">连续回归失败 {c.failCount}/2</span>}>
              <ul className="divide-y divide-zinc-100">
                {list.map((d) => (
                  <li key={d.draftId} className="flex items-center gap-3 py-2">
                    <span className="font-mono text-xs text-zinc-500">{short(d.draftId)}</span>
                    <Link to={`${ROOT}/drafts/${d.draftId}`} className={`flex-1 ${link}`}>{d.title}</Link>
                    <span className="text-xs text-zinc-500">{KIND[d.kind]}</span>
                    <Badge s={DRAFT_STATUS[d.status]} />
                  </li>
                ))}
              </ul>
              {idle && (
                <div className="flex gap-2">
                  <button type="button" className={primary} disabled={again.isPending} onClick={() => again.mutate()}>重新起草</button>
                  <button type="button" className={button} disabled={undo.isPending} onClick={() => undo.mutate()}>重新标注</button>
                </div>
              )}
              {(again.error || undo.error) && <p role="alert" className="text-rose-700">{(again.error ?? undo.error) instanceof ImproveError ? (again.error ?? undo.error)!.message : "操作没有成功。"}</p>}
            </Panel>
          )}
        </div>
        <Panel title="处理记录">
          <ol className="space-y-3 border-l border-zinc-200 pl-4">
            {c.history.map((e, i) => (
              <li key={i} className="relative before:absolute before:top-1.5 before:-left-[20.5px] before:size-2 before:rounded-full before:bg-zinc-300">
                <div>{e.text}</div><div className="text-xs text-zinc-400 tabular-nums">{when(e.at)}</div>
              </li>
            ))}
          </ol>
        </Panel>
      </div>
    </Page>
  );
}
