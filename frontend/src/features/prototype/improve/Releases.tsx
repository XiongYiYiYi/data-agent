import { Check, GitBranch, LoaderCircle, Undo2, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { button, link, primary } from "../actions/store";
import { Fold, Panel } from "../attribution/ui";
import { caseOf, head, isLive, running, STEPS, type Pr } from "./model";
import { Badge, Checks, Missing, Page, Sha, Table, Yaml } from "./parts";
import { gate, MAX_FAILURES, ROOT, SUITE } from "./rules";
import { useStore } from "./store";

// 早期案例不在列表里。
const EARLY: Record<string, string> = { "F-099": "销售健康度怎么样", "F-098": "上周推广费多少" };

const Channel = () => (
  <span className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-2.5 py-1 text-xs text-zinc-600">
    <GitBranch size={13} aria-hidden />发布通道：本地 git 模拟 · GitHub 通道未开启
  </span>
);

export function PrList() {
  const { world } = useStore();
  return (
    <Page title="PR 与回归" sub="同一时间只运行一个 PR。回归通过后自动合并，未通过则关闭。" extra={<Channel />}>
      <Table label="PR 列表" head={["PR", "标题", "类型", "回退题数", "状态", "创建时间"]}>
        {world.prs.map((p) => (
          <tr key={p.no} data-testid="pr" className="hover:bg-zinc-50">
            <td className="text-zinc-500">#{p.no}</td>
            <td className="w-full"><Link to={`${ROOT}/prs/${p.no}`} className="font-medium hover:text-blue-700">{p.title}</Link></td>
            <td className="whitespace-nowrap text-zinc-600">{p.reverts ? "撤销" : "变更"}</td>
            <td className="tabular-nums">{p.status === "回归中" ? "—" : p.run.regressed.length}</td>
            <td><Badge s={p.status} /></td>
            <td className="whitespace-nowrap text-zinc-500 tabular-nums">{p.at}</td>
          </tr>
        ))}
      </Table>
    </Page>
  );
}

function Steps({ p }: { p: Pr }) {
  return (
    <ol aria-label="PR 进度" className="grid grid-cols-4 gap-3 rounded-xl border border-zinc-200 bg-white p-4 text-sm">
      {STEPS.map((s, i) => {
        const failed = p.status === "已关闭" && i === 2;
        const done = i < p.step && !failed;
        const now = p.status === "回归中" && i === p.step;
        return (
          <li key={s} aria-current={now ? "step" : undefined} className="flex items-center gap-2">
            <span className={`flex size-6 items-center justify-center rounded-full text-xs ${failed ? "bg-rose-600 text-white" : done ? "bg-emerald-600 text-white" : now ? "bg-sky-100 text-sky-700" : "bg-zinc-100 text-zinc-400"}`}>
              {failed ? <X size={14} aria-hidden /> : done ? <Check size={14} aria-hidden /> : now ? <LoaderCircle size={14} className="animate-spin" aria-hidden /> : i + 1}
            </span>
            <span className={done || now || failed ? "font-medium" : "text-zinc-400"}>{s}</span>
          </li>
        );
      })}
    </ol>
  );
}

function Outcome({ p }: { p: Pr }) {
  const { world } = useStore();
  if (p.status === "回归中") return <p role="status" className="rounded-xl border border-sky-200 bg-sky-50 px-5 py-3 text-sm text-sky-800">正在{STEPS[p.step]}，可以离开此页面。</p>;
  if (p.status === "已合并") return (
    <p role="status" className="flex justify-between rounded-xl border border-emerald-200 bg-emerald-50 px-5 py-3 text-sm text-emerald-800">
      <span>回归通过，已自动合并为版本 <Sha sha={p.sha!} />{p.reverts && `，${p.reverts} 已撤销`}</span>
      <Link to={`${ROOT}/releases`} className="underline">查看发布历史</Link>
    </p>
  );
  const c = caseOf(world, p.caseId)!;
  const next = world.drafts.filter((d) => d.caseId === c.id).reverse();
  const after = next[next.findIndex((d) => d.id === p.draftId) + 1];
  const round = world.drafts.find((d) => d.id === p.draftId)?.round ?? 1;
  return (
    <p role="status" className="flex justify-between rounded-xl border border-rose-200 bg-rose-50 px-5 py-3 text-sm text-rose-800">
      <span>回归未通过，PR 已关闭。{round >= MAX_FAILURES ? `连续失败 ${MAX_FAILURES} 次，已转人工处理。` : "系统已重新起草，等待审批。"}</span>
      {round < MAX_FAILURES && after ? <Link to={`${ROOT}/drafts/${after.id}`} className="underline">查看新草稿 {after.id}</Link> : <Link to={`${ROOT}/cases/${c.id}`} className="underline">去处理 {c.id}</Link>}
    </p>
  );
}

export function PrDetail({ id }: { id: string }) {
  const { world } = useStore();
  const p = world.prs.find((x) => String(x.no) === id);
  if (!p) return <Missing to={`${ROOT}/prs`} />;
  const c = caseOf(world, p.caseId);
  const finished = p.status !== "回归中";
  const kept = SUITE.passed - p.run.regressed.length;
  return (
    <Page back={[`${ROOT}/prs`, "PR 与回归"]} title={`#${p.no} ${p.title}`} extra={<Badge s={p.status} />}
      sub={<><span>{p.at} 由管理员{p.reverts ? "发起回滚" : "批准"}</span><code className="text-xs">improve/{p.reverts ? `revert-${p.reverts}` : p.draftId?.toLowerCase() ?? p.caseId.toLowerCase()}</code>
        {p.draftId && <Link to={`${ROOT}/drafts/${p.draftId}`} className={link}>草稿 {p.draftId}</Link>}
        {c && <Link to={`${ROOT}/cases/${c.id}`} className={link}>案例 {c.id}</Link>}</>}>
      <Steps p={p} />
      <Outcome p={p} />
      <div className="grid grid-cols-2 items-start gap-5">
        <Panel title="通过条件" extra={<span className="text-xs text-zinc-500">原有 {SUITE.total} 题，基线通过 {SUITE.passed} 题</span>}>
          {finished ? <Checks items={gate(p.run, !!p.reverts)} /> : <p className="text-zinc-500">等待回归结果…</p>}
          {p.reverts && <p className="text-xs text-zinc-500">撤销 PR 不检查新题，随原变更加入的回归题一并移除。</p>}
        </Panel>
        <Panel title="回退的题目" extra={finished && <span className="text-xs text-zinc-500 tabular-nums">仍通过 {kept}/{SUITE.passed}</span>}>
          {!finished ? <p className="text-zinc-500">等待回归结果…</p> : p.run.regressed.length ? (
            <ul className="divide-y divide-zinc-100">{p.run.regressed.map(([q, t]) => <li key={q} className="flex gap-3 py-1.5"><code className="text-xs leading-5 text-zinc-500">{q}</code>{t}</li>)}</ul>
          ) : <p className="text-zinc-500">没有回退的题目。</p>}
        </Panel>
      </div>
      <Panel title="改动内容">
        <Yaml change={p.change} revert={!!p.reverts} />
        <div className="overflow-hidden rounded-lg border border-zinc-200">
          <div className="border-b border-zinc-200 bg-zinc-50 px-3 py-1.5 font-mono text-xs text-zinc-500">backend/evals/regression.yaml</div>
          <pre className={`overflow-x-auto px-3 py-2 font-mono text-xs leading-5 ${p.reverts ? "bg-rose-50 text-rose-800" : "bg-emerald-50 text-emerald-800"}`}>
            {[`- id: fixed-${p.caseId.toLowerCase()}`, "  category: fixed", `  question: ${JSON.stringify(c?.question ?? EARLY[p.caseId])}`, `  expect: {metrics: [${p.change.kind === "synonym" ? p.change.target : p.change.metrics.join(", ")}]}`].map((l) => `${p.reverts ? "-" : "+"} ${l}`).join("\n")}
          </pre>
        </div>
      </Panel>
    </Page>
  );
}

export function ReleaseList() {
  const { world, run } = useStore();
  const go = useNavigate();
  const [ask, setAsk] = useState<string>();
  const busy = running(world);
  return (
    <Page title="发布历史" sub={<><span>当前版本 <Sha sha={head(world)} /></span><span>版本号即提交号。回滚会生成一个撤销该提交的 PR，同样经过回归。</span></>} extra={<Channel />}>
      {busy && <p className="rounded-xl border border-sky-200 bg-sky-50 px-5 py-3 text-sm text-sky-800"><Link to={`${ROOT}/prs/${busy.no}`} className="underline">PR #{busy.no}</Link> 正在回归，结束后才能回滚。</p>}
      <ol aria-label="发布历史" className="divide-y divide-zinc-100 rounded-xl border border-zinc-200 bg-white text-sm">
        {world.releases.map((r, i) => (
          <li key={r.sha} data-testid="release" className="space-y-3 px-5 py-4">
            <div className="flex items-start gap-4">
              <div className="w-20 shrink-0"><Sha sha={r.sha} />{i === 0 && <div className="mt-1 text-xs text-blue-700">当前版本</div>}</div>
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex items-center gap-2">
                  <span className={`font-medium ${r.revertedBy ? "text-zinc-500 line-through" : ""}`}>{r.title}</span>
                  {isLive(r) && <Badge s="生效中" />}
                  {r.revertedBy && <Badge s="已回滚" />}
                </div>
                <div className="flex flex-wrap gap-x-3 text-xs text-zinc-500">
                  <span className="tabular-nums">{r.at}</span>
                  {r.pr > 0 && <Link to={`${ROOT}/prs/${r.pr}`} className={link}>PR #{r.pr}</Link>}
                  {r.caseId && (caseOf(world, r.caseId) ? <Link to={`${ROOT}/cases/${r.caseId}`} className={link}>{r.caseId}</Link> : <span>{r.caseId}</span>)}
                  {r.change && <span>回退 {r.regressed} 题</span>}
                  {r.reverts && <span>撤销了 {r.reverts}</span>}
                  {r.revertedBy && <span>由 {r.revertedBy} 撤销</span>}
                </div>
                {r.change && <Fold title="查看改动"><Yaml change={r.change} revert={!!r.reverts} /></Fold>}
              </div>
              {isLive(r) && <button type="button" aria-label={`回滚 ${r.sha}`} className={button} disabled={!!busy} onClick={() => setAsk(r.sha)}><Undo2 size={14} aria-hidden />回滚</button>}
            </div>
            {ask === r.sha && !busy && (
              <div role="group" aria-label="确认回滚" className="flex items-center justify-between gap-4 rounded-lg bg-amber-50 p-3 text-amber-900">
                <span>将创建撤销 {r.sha} 的 PR，之后的其他变更保留。合并后 {r.caseId} 转为人工处理。</span>
                <span className="flex gap-2">
                  <button type="button" className={primary} onClick={() => { run({ type: "revert", sha: r.sha }); go(`${ROOT}/prs/${world.prs[0].no + 1}`); }}>创建撤销 PR</button>
                  <button type="button" className={button} onClick={() => setAsk(undefined)}>取消</button>
                </span>
              </div>
            )}
          </li>
        ))}
      </ol>
    </Page>
  );
}
