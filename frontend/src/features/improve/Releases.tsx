import { GitBranch, Undo2 } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { ImproveError, getRelease, listReleases, revertRelease } from "../../api/improve";
import { button, link, primary, RELEASE_STATUS, ROOT, short, STAGE, when } from "./labels";
import { Badge, Checks, Diff, Missing, Page, Panel, Sha, Table } from "./parts";

const Channel = ({ name }: { name: string }) => (
  <span className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-2.5 py-1 text-xs text-zinc-600">
    <GitBranch size={13} aria-hidden />发布通道：{name === "local" ? "本地 git 模拟" : name === "github" ? "GitHub" : "已关闭"}
  </span>
);

export function ReleaseList({ userId }: { userId: string }) {
  const query = useQuery({
    queryKey: ["improve", userId, "releases"],
    queryFn: listReleases,
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "running") ? 2000 : false),
  });
  const data = query.data;
  const busy = data?.items.some((r) => r.status === "running");
  return (
    <Page title="发布与回归" sub={data && <><span>当前版本 <Sha sha={data.version || "初始"} /></span><span>同一时间只运行一个发布。回归通过后自动合并。</span></>} extra={data && <Channel name={data.channel} />}>
      {busy && <p className="rounded-xl border border-sky-200 bg-sky-50 px-5 py-3 text-sm text-sky-800">有一次发布正在回归，结束后才能批准或回滚。</p>}
      {query.isPending && <p className="py-10 text-center text-sm text-zinc-400">正在读取发布…</p>}
      {data && (
        <Table label="发布列表" head={["发布", "标题", "类型", "回退题数", "状态", "创建时间"]}>
          {data.items.map((r) => (
            <tr key={r.releaseId} data-testid="release" className="hover:bg-zinc-50">
              <td className="text-zinc-500">{r.number ? `#${r.number}` : short(r.releaseId)}</td>
              <td className="w-full"><Link to={`${ROOT}/releases/${r.releaseId}`} className="font-medium hover:text-blue-700">{r.title}</Link></td>
              <td className="whitespace-nowrap text-zinc-600">{r.kind === "revert" ? "回滚" : "变更"}</td>
              <td className="tabular-nums">{r.report ? r.report.regressions.length : "—"}</td>
              <td><Badge s={RELEASE_STATUS[r.status]} /></td>
              <td className="whitespace-nowrap text-zinc-500 tabular-nums">{when(r.createdAt)}</td>
            </tr>
          ))}
          {!data.items.length && <tr><td colSpan={6} className="py-10! text-center text-zinc-500">还没有发布记录</td></tr>}
        </Table>
      )}
    </Page>
  );
}

export function ReleaseDetail({ id, userId }: { id: string; userId: string }) {
  const query = useQuery({
    queryKey: ["improve", userId, "release", id],
    queryFn: () => getRelease(id),
    retry: 1,
    refetchInterval: (q) => (q.state.data?.status === "running" ? 2000 : false),
  });
  const r = query.data;
  if (query.isPending) return <p className="p-10 text-center text-sm text-zinc-400">正在读取发布…</p>;
  if (query.error instanceof ImproveError && query.error.status === 404) return <Missing to={`${ROOT}/releases`} />;
  if (!r) return <p role="alert" className="p-10 text-center text-sm text-rose-700">发布读取失败。</p>;
  const report = r.report;
  return (
    <Page back={[`${ROOT}/releases`, "发布与回归"]} title={r.title} extra={<Badge s={RELEASE_STATUS[r.status]} />}
      sub={<><span>{when(r.createdAt)}</span>{r.commit && <Sha sha={r.commit} />}<Link to={`${ROOT}/drafts/${r.draftId}`} className={link}>草稿 {short(r.draftId)}</Link><Link to={`${ROOT}/cases/${r.caseId}`} className={link}>案例 {short(r.caseId)}</Link></>}>
      {r.status === "running" && <p role="status" className="rounded-xl border border-sky-200 bg-sky-50 px-5 py-3 text-sm text-sky-800">正在{STAGE[r.stage] ?? r.stage}，可以离开此页面。</p>}
      {r.status === "merged" && <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-5 py-3 text-sm text-emerald-800">回归通过，已自动合并{r.commit && <>为版本 <Sha sha={r.commit} /></>}。</p>}
      {r.status === "failed" && <p role="status" className="rounded-xl border border-rose-200 bg-rose-50 px-5 py-3 text-sm text-rose-800">{report?.summary || "回归未通过，发布已关闭。"}</p>}
      {r.status === "error" && <p role="status" className="rounded-xl border border-rose-200 bg-rose-50 px-5 py-3 text-sm text-rose-800">{r.error || "发布出错，草稿已回到待审批。"}</p>}
      {r.status === "reverted" && <p role="status" className="rounded-xl border border-zinc-200 bg-zinc-50 px-5 py-3 text-sm text-zinc-700">这次变更已被回滚。</p>}
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Panel title="通过条件">
          {report ? <Checks items={report.checks} /> : <p className="text-zinc-500">等待回归结果…</p>}
        </Panel>
        <Panel title="回退的题目" extra={report && <span className="text-xs text-zinc-500 tabular-nums">原有通过 {report.baseOk} 题，变更后通过 {report.ok}/{report.total}</span>}>
          {!report ? <p className="text-zinc-500">等待回归结果…</p> : report.regressions.length ? (
            <ul className="divide-y divide-zinc-100">{report.regressions.map((x) => <li key={x.id} className="flex gap-3 py-1.5"><code className="text-xs text-zinc-500">{x.id}</code>{x.question}</li>)}</ul>
          ) : <p className="text-zinc-500">没有回退的题目。</p>}
        </Panel>
      </div>
      <Panel title="改动内容">
        {r.files.length ? r.files.map((f) => <Diff key={f.path} path={f.path} diff={f.diff} />) : <p className="text-zinc-500">还没有生成改动。</p>}
      </Panel>
    </Page>
  );
}

export function History({ userId }: { userId: string }) {
  const client = useQueryClient();
  const go = useNavigate();
  const [ask, setAsk] = useState<string>();
  const query = useQuery({
    queryKey: ["improve", userId, "releases"],
    queryFn: listReleases,
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "running") ? 2000 : false),
  });
  const undo = useMutation({
    mutationFn: (id: string) => revertRelease(id),
    onSuccess: (r) => {
      void client.invalidateQueries({ queryKey: ["improve", userId] });
      if (r) go(`${ROOT}/releases/${r.releaseId}`);
    },
  });
  const data = query.data;
  const busy = data?.items.some((r) => r.status === "running");
  const live = data?.items.filter((r) => r.kind === "change" && r.status === "merged") ?? [];
  return (
    <Page title="发布历史" sub={data && <><span>当前版本 <Sha sha={data.version || "初始"} /></span><span>版本号即提交号。回滚会生成一个撤销该提交的发布，同样经过回归。</span></>} extra={data && <Channel name={data.channel} />}>
      {busy && <p className="rounded-xl border border-sky-200 bg-sky-50 px-5 py-3 text-sm text-sky-800">有一次发布正在回归，结束后才能回滚。</p>}
      {data && (
        <ol aria-label="发布历史" className="divide-y divide-zinc-100 rounded-xl border border-zinc-200 bg-white text-sm">
          {live.map((r, i) => (
            <li key={r.releaseId} className="space-y-3 px-5 py-4">
              <div className="flex items-start gap-4">
                <div className="w-20 shrink-0">{r.commit ? <Sha sha={r.commit} /> : "—"}{i === 0 && <div className="mt-1 text-xs text-blue-700">当前版本</div>}</div>
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex items-center gap-2">
                    <Link to={`${ROOT}/releases/${r.releaseId}`} className="font-medium hover:text-blue-700">{r.title}</Link>
                    <Badge s="已发布" />
                  </div>
                  <div className="flex flex-wrap gap-x-3 text-xs text-zinc-500">
                    <span className="tabular-nums">{when(r.finishedAt ?? r.createdAt)}</span>
                    <Link to={`${ROOT}/cases/${r.caseId}`} className={link}>{short(r.caseId)}</Link>
                    {r.report && <span>回退 {r.report.regressions.length} 题</span>}
                  </div>
                </div>
                {r.canRevert && (
                  <button type="button" aria-label={`回滚 ${r.commit ?? r.releaseId}`} className={button} disabled={!!busy} onClick={() => setAsk(r.releaseId)}>
                    <Undo2 size={14} aria-hidden />回滚
                  </button>
                )}
              </div>
              {ask === r.releaseId && !busy && (
                <div role="group" aria-label="确认回滚" className="flex flex-wrap items-center justify-between gap-4 rounded-lg bg-amber-50 p-3 text-amber-900">
                  <span>将创建撤销这次变更的发布，之后的其他变更保留。合并后对应案例转为人工处理。</span>
                  <span className="flex gap-2">
                    <button type="button" className={primary} disabled={undo.isPending} onClick={() => undo.mutate(r.releaseId)}>创建回滚</button>
                    <button type="button" className={button} onClick={() => setAsk(undefined)}>取消</button>
                  </span>
                </div>
              )}
            </li>
          ))}
          {!live.length && <li className="px-5 py-10 text-center text-zinc-500">还没有生效中的变更。</li>}
        </ol>
      )}
      {undo.error && <p role="alert" className="text-sm text-rose-700">{undo.error instanceof ImproveError ? undo.error.message : "回滚没有成功。"}</p>}
    </Page>
  );
}
