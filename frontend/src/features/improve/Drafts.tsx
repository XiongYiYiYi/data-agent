import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { ImproveError, approveDraft, getCase, getDraft, listDrafts, listReleases, rejectDraft, retrialDraft, rewriteQuestion } from "../../api/improve";
import type { ChangeDraft } from "../../api/generated";
import { button, DRAFT_STATUS, field, KIND, link, PERIOD, primary, ROOT, short, when } from "./labels";
import { AnswerBox, Badge, Checks, Missing, Page, Panel, Sha, Table } from "./parts";

function fields(d: ChangeDraft): [string, string][] {
  const c = d.change;
  if (!c) return [];
  if (c.kind === "synonym") return [["目标", c.target], ["新增同义词", c.alias]];
  return [
    ["模板", `${c.name}（${c.key}）`],
    ["关键词", c.keywords.join("、")],
    ["指标", c.metrics.join("、")],
    ["维度", c.dimensions?.join("、") || "不拆分"],
    ["默认时间", PERIOD[c.period ?? ""] ?? c.period ?? ""],
    ["其他", [c.compare && "对比上一周期", c.limit && `取前 ${c.limit} 名`].filter(Boolean).join("，") || "无"],
  ];
}

export function DraftList({ userId }: { userId: string }) {
  const query = useQuery({ queryKey: ["improve", userId, "drafts"], queryFn: () => listDrafts(), retry: 1 });
  return (
    <Page title="变更草稿" sub="只允许新增同义词和新增查询模板。草稿由模型起草，经代码校验和原案例试跑后交给管理员审批。">
      {query.isPending && <p className="py-10 text-center text-sm text-zinc-400">正在读取草稿…</p>}
      {query.isError && <p role="alert" className="py-10 text-center text-sm text-rose-700">草稿读取失败。</p>}
      {query.data && (
        <Table label="变更草稿" head={["编号", "变更", "类型", "来源案例", "轮次", "状态"]}>
          {query.data.items.map((d) => (
            <tr key={d.draftId} data-testid="draft" className="hover:bg-zinc-50">
              <td className="whitespace-nowrap font-mono text-xs text-zinc-500">{short(d.draftId)}</td>
              <td className="w-full"><Link to={`${ROOT}/drafts/${d.draftId}`} className="font-medium hover:text-blue-700">{d.title}</Link></td>
              <td className="whitespace-nowrap text-zinc-600">{KIND[d.kind]}</td>
              <td className="whitespace-nowrap"><Link to={`${ROOT}/cases/${d.caseId}`} className={link}>{short(d.caseId)}</Link></td>
              <td className="whitespace-nowrap text-zinc-600">第 {d.seq} 轮</td>
              <td><Badge s={DRAFT_STATUS[d.status]} /></td>
            </tr>
          ))}
          {!query.data.items.length && <tr><td colSpan={6} className="py-10! text-center text-zinc-500">还没有变更草稿</td></tr>}
        </Table>
      )}
    </Page>
  );
}

function Approval({ d, busy, userId }: { d: ChangeDraft; busy: boolean; userId: string }) {
  const client = useQueryClient();
  const go = useNavigate();
  const [mode, setMode] = useState<"approve" | "reject">();
  const [reason, setReason] = useState("");
  const refresh = () => void client.invalidateQueries({ queryKey: ["improve", userId] });
  const ok = d.status === "pending" && !d.stale && d.privacy.ok && d.checks.every((c) => c.ok);
  const approve = useMutation({
    mutationFn: () => approveDraft(d.draftId),
    onSuccess: async () => {
      refresh();
      const releases = await listReleases();
      const found = releases?.items.find((r) => r.draftId === d.draftId && r.kind === "change");
      go(found ? `${ROOT}/releases/${found.releaseId}` : `${ROOT}/releases`);
    },
  });
  const reject = useMutation({
    mutationFn: () => rejectDraft(d.draftId, reason),
    onSuccess: refresh,
  });
  return (
    <Panel title="审批">
      <p className="leading-6 text-zinc-600">批准后创建 PR，并把本案例加入回归集。新题通过、无越权和数字错误、原有通过题回退不超过 2 道时自动合并发布；未通过则自动重新起草，连续失败 2 次转人工。</p>
      {d.seq === 2 && <p className="text-rose-700">上一轮回归未通过。这一轮再失败将转人工处理。</p>}
      {busy && <p className="text-amber-800">已有发布正在回归，结束后才能批准新的变更。</p>}
      {d.stale && <p className="text-rose-700">这份草稿与之后发布的配置冲突，请重新试跑或驳回。</p>}
      {!d.privacy.ok && <p className="text-rose-700">{d.privacy.note}。改写提问后才能批准。</p>}
      {!mode && (
        <div className="flex gap-2">
          <button type="button" className={primary} disabled={busy || !ok} onClick={() => setMode("approve")}>批准</button>
          <button type="button" className={button} onClick={() => setMode("reject")}>驳回</button>
        </div>
      )}
      {mode === "approve" && (
        <div role="group" aria-label="确认批准" className="space-y-3 rounded-lg bg-zinc-50 p-3">
          <p>确认后，写入回归集的提问是“{d.question}”，请确认其中没有敏感信息。</p>
          <div className="flex gap-2">
            <button type="button" className={primary} disabled={approve.isPending} onClick={() => approve.mutate()}>确认批准并创建 PR</button>
            <button type="button" className={button} onClick={() => setMode(undefined)}>取消</button>
          </div>
        </div>
      )}
      {mode === "reject" && (
        <div role="group" aria-label="确认驳回" className="space-y-3 rounded-lg bg-zinc-50 p-3">
          <input aria-label="驳回理由" placeholder="驳回理由（选填）" maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} className={`${field} w-full`} />
          <div className="flex gap-2">
            <button type="button" className={primary} disabled={reject.isPending} onClick={() => reject.mutate()}>确认驳回</button>
            <button type="button" className={button} onClick={() => setMode(undefined)}>取消</button>
          </div>
        </div>
      )}
      {(approve.error || reject.error) && <p role="alert" className="text-rose-700">{((approve.error ?? reject.error) as ImproveError).message}</p>}
    </Panel>
  );
}

export function DraftDetail({ id, userId }: { id: string; userId: string }) {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["improve", userId, "draft", id],
    queryFn: () => getDraft(id),
    retry: 1,
    refetchInterval: (q) => (q.state.data?.status === "approved" ? 2000 : false),
  });
  const releases = useQuery({
    queryKey: ["improve", userId, "releases"],
    queryFn: listReleases,
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "running") ? 2000 : false),
  });
  const d = query.data;
  const source = useQuery({
    queryKey: ["improve", userId, "case", d?.caseId],
    queryFn: () => getCase(d!.caseId),
    enabled: !!d,
  });
  const [question, setQuestion] = useState<string | null>(null);
  const rewrite = useMutation({
    mutationFn: () => rewriteQuestion(id, question ?? d!.question),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["improve", userId] }),
  });
  const retrial = useMutation({
    mutationFn: () => retrialDraft(id),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["improve", userId] }),
  });
  if (query.isPending) return <p className="p-10 text-center text-sm text-zinc-400">正在读取草稿…</p>;
  if (query.error instanceof ImproveError && query.error.status === 404) return <Missing to={`${ROOT}/drafts`} />;
  if (!d) return <p role="alert" className="p-10 text-center text-sm text-rose-700">草稿读取失败。</p>;
  const open = d.status === "pending" || d.status === "invalid";
  const checks = [...d.checks, d.privacy];
  const ok = checks.every((c) => c.ok);
  const release = releases.data?.items.find((r) => r.draftId === d.draftId);
  const busy = !!releases.data?.items.some((r) => r.status === "running");
  return (
    <Page back={[`${ROOT}/drafts`, "变更草稿"]} title={d.title} extra={<Badge s={DRAFT_STATUS[d.status]} />}
      sub={<><span className="font-mono text-xs">{short(d.draftId)}</span><span>{KIND[d.kind]}</span><span>第 {d.seq} 轮</span><span>基于 <Sha sha={d.baseVersion || "初始"} /></span><Link to={`${ROOT}/cases/${d.caseId}`} className={link}>案例 {short(d.caseId)}</Link></>}>
      {release && (
        <div className="flex items-center justify-between rounded-xl border border-zinc-200 bg-white px-5 py-3 text-sm">
          <span>{d.status === "failed" ? "这份草稿没有通过回归。" : d.status === "merged" ? "这份草稿已通过回归并发布。" : d.status === "reverted" ? "这份草稿对应的变更已回滚。" : "这份草稿正在回归。"}</span>
          <Link to={`${ROOT}/releases/${release.releaseId}`} className={link}>查看发布</Link>
        </div>
      )}
      {(d.status === "invalid" || d.status === "rejected") && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-5 py-3 text-sm text-rose-800">
          {d.status === "rejected" ? `已驳回${d.decisionNote ? `：${d.decisionNote}` : ""}。` : d.failure || "配置没有通过代码校验，未试跑，也不能批准。"}
        </div>
      )}
      <Panel title="原案例试跑" extra={source.data && <span className="text-xs text-zinc-500">以提问人（{source.data.userId}）的身份执行</span>}>
        <p className="font-medium">“{source.data?.question ?? d.question}”</p>
        {d.question !== source.data?.question && source.data && <p className="text-zinc-600">写入回归集的提问已改写为“{d.question}”。</p>}
        <div className="grid gap-4 lg:grid-cols-2">
          <AnswerBox label="变更前" result={d.before} />
          <AnswerBox label="变更后" result={d.after} good={d.after?.status === "succeeded"} />
        </div>
        {open && (
          <div className="space-y-2">
            <label className="block space-y-1">
              <span className="text-zinc-600">改写写入回归集的提问</span>
              <input aria-label="回归提问" value={question ?? d.question} onChange={(e) => setQuestion(e.target.value)} maxLength={100} className={`${field} w-full`} />
            </label>
            <div className="flex gap-2">
              <button type="button" className={primary} disabled={rewrite.isPending || (question ?? d.question) === d.question} onClick={() => rewrite.mutate()}>改写并重新试跑</button>
              <button type="button" className={button} disabled={retrial.isPending} onClick={() => retrial.mutate()}>重新试跑</button>
            </div>
            {(rewrite.error || retrial.error) && <p role="alert" className="text-rose-700">{((rewrite.error ?? retrial.error) as ImproveError).message}</p>}
          </div>
        )}
      </Panel>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Panel title="结构化配置">
          <p className="text-zinc-600"><span className="text-zinc-400">起草理由：</span>{d.reason || "—"}</p>
          <dl className="space-y-1.5">
            {fields(d).map(([k, v]) => <div key={k} className="flex gap-3"><dt className="w-20 shrink-0 text-zinc-500">{k}</dt><dd>{v}</dd></div>)}
          </dl>
          {!d.change && <p className="text-zinc-500">{d.failure || "模型没有给出变更。"}</p>}
          <p className="text-xs text-zinc-400">起草于 {when(d.createdAt)}</p>
        </Panel>
        <div className="space-y-5">
          <Panel title="代码校验" extra={<span className={`text-xs ${ok ? "text-emerald-700" : "text-rose-700"}`}>{ok ? "全部通过" : "未通过"}</span>}>
            <Checks items={checks} />
          </Panel>
          {d.status === "pending" && <Approval d={d} busy={busy} userId={userId} />}
        </div>
      </div>
    </Page>
  );
}
