import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { button, field, link, primary } from "../actions/store";
import { Fold, Panel } from "../attribution/ui";
import { caseOf, head, latest, live, running, type Draft } from "./model";
import { AnswerBox, Badge, Checks, Missing, Page, Sha, Table, Yaml } from "./parts";
import { KIND_NAMES, MAX_FAILURES, MAX_REGRESSIONS, nameOf, PERIODS, ROOT, TARGETS, titleOf, valid, validate, type Change } from "./rules";
import { useStore } from "./store";

export function DraftList() {
  const { world } = useStore();
  return (
    <Page title="变更草稿" sub="只允许新增同义词和新增查询模板。草稿由模型起草，经代码校验和原案例试跑后交给管理员审批。">
      <Table label="变更草稿" head={["编号", "变更", "类型", "来源案例", "轮次", "状态"]}>
        {world.drafts.map((d) => (
          <tr key={d.id} data-testid="draft" className="hover:bg-zinc-50">
            <td className="whitespace-nowrap text-zinc-500">{d.id}</td>
            <td className="w-full"><Link to={`${ROOT}/drafts/${d.id}`} className="font-medium hover:text-blue-700">{titleOf(d.change)}</Link></td>
            <td className="whitespace-nowrap text-zinc-600">{KIND_NAMES[d.change.kind]}</td>
            <td className="whitespace-nowrap"><Link to={`${ROOT}/cases/${d.caseId}`} className={link}>{d.caseId}</Link></td>
            <td className="whitespace-nowrap text-zinc-600">第 {d.round} 轮</td>
            <td><Badge s={d.status} /></td>
          </tr>
        ))}
      </Table>
    </Page>
  );
}

function fields(c: Change): [string, string][] {
  if (c.kind === "synonym") return [["目标", `${nameOf(c.target)}（${c.target}）`], ["新增同义词", c.alias], ["已有同义词", TARGETS[c.target]?.aliases.join("、") || "无"]];
  return [
    ["模板", `${c.name}（${c.key}）`], ["关键词", c.keywords.join("、")], ["指标", c.metrics.map(nameOf).join("、")],
    ["维度", c.dimensions.map(nameOf).join("、") || "不拆分"], ["默认时间", PERIODS[c.period] ?? c.period],
    ["其他", [c.compare && "对比上一周期", c.limit && `取前 ${c.limit} 名`].filter(Boolean).join("，") || "无"],
  ];
}

function Approval({ d, ok }: { d: Draft; ok: boolean }) {
  const { world, run } = useStore();
  const go = useNavigate();
  const [mode, setMode] = useState<"approve" | "reject">();
  const [reason, setReason] = useState("");
  const busy = running(world);
  return (
    <Panel title="审批">
      <p className="leading-6 text-zinc-600">批准后创建 PR，并把 {d.caseId} 加入回归集。新题通过、无越权和数字错误、原有通过题回退不超过 {MAX_REGRESSIONS} 道时自动合并发布；未通过则自动重新起草，连续失败 {MAX_FAILURES} 次转人工。</p>
      {d.round === MAX_FAILURES && <p className="text-rose-700">上一轮回归未通过。这一轮再失败将转人工处理。</p>}
      {busy && <p className="text-amber-800"><Link to={`${ROOT}/prs/${busy.no}`} className="underline">PR #{busy.no}</Link> 正在回归，结束后才能批准新的变更。</p>}
      {!ok && <p className="text-rose-700">这份草稿与之后发布的配置冲突，请驳回后重新起草。</p>}
      {!mode && (
        <div className="flex gap-2">
          <button type="button" className={primary} disabled={!!busy || !ok} onClick={() => setMode("approve")}>批准</button>
          <button type="button" className={button} onClick={() => setMode("reject")}>驳回</button>
        </div>
      )}
      {mode === "approve" && (
        <div role="group" aria-label="确认批准" className="space-y-3 rounded-lg bg-zinc-50 p-3">
          <p>确认后，案例原文“{caseOf(world, d.caseId)!.question}”会写入仓库里的回归集，请确认其中没有敏感信息。</p>
          <div className="flex gap-2">
            <button type="button" className={primary} onClick={() => { run({ type: "approve", id: d.id }); go(`${ROOT}/prs/${world.prs[0].no + 1}`); }}>确认批准并创建 PR</button>
            <button type="button" className={button} onClick={() => setMode(undefined)}>取消</button>
          </div>
        </div>
      )}
      {mode === "reject" && (
        <div role="group" aria-label="确认驳回" className="space-y-3 rounded-lg bg-zinc-50 p-3">
          <input aria-label="驳回理由" placeholder="驳回理由（选填）" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} className={`${field} w-full`} />
          <div className="flex gap-2">
            <button type="button" className={primary} onClick={() => run({ type: "reject", id: d.id, reason })}>确认驳回</button>
            <button type="button" className={button} onClick={() => setMode(undefined)}>取消</button>
          </div>
        </div>
      )}
    </Panel>
  );
}

export function DraftDetail({ id }: { id: string }) {
  const { world, run } = useStore();
  const go = useNavigate();
  const d = world.drafts.find((x) => x.id === id);
  if (!d) return <Missing to={`${ROOT}/drafts`} />;
  const c = caseOf(world, d.caseId)!;
  const open = d.status === "待审批" || d.status === "校验未通过";
  // 已处理的草稿按起草时的配置展示校验结果。
  const checks = validate(d.change, open ? live(world) : []);
  const ok = valid(checks);
  const last = latest(world, c.id)!;
  const retry = last.id === d.id && c.status === "起草中" && (d.status === "校验未通过" || d.status === "已驳回");
  return (
    <Page back={[`${ROOT}/drafts`, "变更草稿"]} title={titleOf(d.change)} extra={<Badge s={d.status} />}
      sub={<><span>{d.id}</span><span>{KIND_NAMES[d.change.kind]}</span><span>第 {d.round} 轮</span><span>基于 <Sha sha={open ? head(world) : d.base} /></span><Link to={`${ROOT}/cases/${c.id}`} className={link}>案例 {c.id}</Link></>}>
      {d.pr && (
        <div className="flex items-center justify-between rounded-xl border border-zinc-200 bg-white px-5 py-3 text-sm">
          <span>{d.status === "回归未通过" ? "这份草稿没有通过回归。" : d.status === "已发布" ? "这份草稿已通过回归并发布。" : "这份草稿正在回归。"}</span>
          <span className="flex gap-4">
            {last.id !== d.id && <Link to={`${ROOT}/drafts/${last.id}`} className={link}>查看新草稿 {last.id}</Link>}
            <Link to={`${ROOT}/prs/${d.pr}`} className={link}>查看 PR #{d.pr}</Link>
          </span>
        </div>
      )}
      {(d.status === "校验未通过" || d.status === "已驳回") && (
        <div className="flex items-center justify-between gap-4 rounded-xl border border-rose-200 bg-rose-50 px-5 py-3 text-sm text-rose-800">
          <span>{d.status === "已驳回" ? `已驳回${d.reason ? `：${d.reason}` : ""}。` : "配置没有通过代码校验，未试跑，也不能批准。"}</span>
          {retry && (
            <span className="flex gap-2">
              <button type="button" className={primary} onClick={() => { run({ type: "redraft", id: c.id }); go(`${ROOT}/drafts/D-${world.drafts.length + 18}`); }}>重新起草</button>
              <button type="button" className={button} onClick={() => { run({ type: "relabel", id: c.id }); go(`${ROOT}/cases/${c.id}`); }}>重新标注</button>
            </span>
          )}
        </div>
      )}
      <Panel title="原案例试跑" extra={<span className="text-xs text-zinc-500">以提问人（{c.who}）的身份执行</span>}>
        <p className="font-medium">“{c.question}”</p>
        <div className="grid grid-cols-2 gap-4">
          <AnswerBox label="变更前" a={c.before} />
          {d.after.how ? <AnswerBox label="变更后" a={d.after} good /> : <div className="flex items-center justify-center rounded-lg border border-dashed border-zinc-300 text-zinc-500">校验未通过，没有试跑</div>}
        </div>
      </Panel>
      <div className="grid grid-cols-2 items-start gap-5">
        <Panel title="结构化配置">
          <p className="text-zinc-600"><span className="text-zinc-400">起草理由：</span>{d.why}</p>
          <dl className="space-y-1.5">
            {fields(d.change).map(([k, v]) => <div key={k} className="flex gap-3"><dt className="w-20 shrink-0 text-zinc-500">{k}</dt><dd>{v}</dd></div>)}
          </dl>
          <Fold title="查看写入仓库的 YAML"><Yaml change={d.change} /></Fold>
        </Panel>
        <div className="space-y-5">
          <Panel title="代码校验" extra={<span className={`text-xs ${ok ? "text-emerald-700" : "text-rose-700"}`}>{ok ? "全部通过" : "未通过"}</span>}><Checks items={checks} /></Panel>
          {d.status === "待审批" && <Approval d={d} ok={ok} />}
        </div>
      </div>
    </Page>
  );
}
