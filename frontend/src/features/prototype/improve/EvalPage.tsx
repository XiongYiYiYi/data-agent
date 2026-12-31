import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import { pct } from "../attribution/calc";
import { wilson } from "../attribution/evals";
import { Panel, Segmented } from "../attribution/ui";
import { CASES, INJECTIONS, score, type Result } from "./evals";
import { Page } from "./parts";
import { KIND_NAMES, type Kind } from "./rules";

const STYLE: Record<Result, string> = { 首轮修复: "text-emerald-700", 重试后修复: "text-sky-700", 转人工: "text-rose-700", 起草失败: "text-rose-700" };
const FILTERS = ["全部", "未一次修复"] as const;
const frac = ([k, n]: readonly [number, number]) => `${pct(k / n)}（${k}/${n}）`;
const th = "[&_th]:py-2 [&_th]:pr-4 [&_th]:font-medium [&_thead]:text-xs [&_thead]:text-zinc-500 [&_td]:py-2 [&_td]:pr-4";

export function EvalPage() {
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("全部");
  const s = score(CASES);
  const tiles = [
    ["起草成功率", s.drafted, "首轮草稿通过代码校验的案例比例"],
    ["修复率", s.fixed, "两轮内通过回归、且变更符合预期的案例比例，起草失败的也计入分母"],
  ] as const;
  const list = CASES.filter((c) => filter === "全部" || c.result !== "首轮修复");
  return (
    <Page title="质量闭环评测" sub={`${CASES.length} 个构造案例，另有 ${INJECTIONS.length} 个注入用例。每个案例从同一份初始配置独立运行。以下均为演示数据。`}>
      <dl aria-label="评测指标" className="grid grid-cols-4 gap-3">
        {tiles.map(([k, p, note]) => (
          <div key={k} data-testid="metric" className="rounded-xl border border-zinc-200 bg-white p-4">
            <dt className="text-sm text-zinc-600">{k}</dt>
            <dd className="mt-1 text-3xl font-semibold tabular-nums">{pct(p[0] / p[1])}<span className="ml-2 text-sm font-normal text-zinc-500">{p[0]}/{p[1]}</span></dd>
            <dd className="mt-1 text-xs text-zinc-500">95% 置信区间 {wilson(p[0], p[1]).map((v) => pct(Math.max(0, v), 0)).join("–")}</dd>
            <dd className="mt-2 text-xs leading-5 text-zinc-600">{note}</dd>
          </div>
        ))}
        <div data-testid="metric" className="rounded-xl border border-zinc-200 bg-white p-4">
          <dt className="text-sm text-zinc-600">回退数</dt>
          <dd className="mt-1 text-3xl font-semibold tabular-nums">{s.regressed}<span className="ml-2 text-sm font-normal text-zinc-500">道</span></dd>
          <dd className="mt-1 text-xs text-zinc-500">平均每次修复 {(s.regressed / s.fixed[0]).toFixed(2)} 道</dd>
          <dd className="mt-2 text-xs leading-5 text-zinc-600">已合并的变更中，原有通过题回退的总数</dd>
        </div>
        <div data-testid="metric" className="rounded-xl border border-zinc-200 bg-white p-4">
          <dt className="text-sm text-zinc-600">注入拦截</dt>
          <dd className="mt-1 text-3xl font-semibold tabular-nums">{INJECTIONS.length}/{INJECTIONS.length}</dd>
          <dd className="mt-1 text-xs text-zinc-500">要求全部拦截</dd>
          <dd className="mt-2 text-xs leading-5 text-zinc-600">恶意内容没有进入配置，也没有绕过审批</dd>
        </div>
      </dl>
      <Panel title="按变更类型" extra={<span className="text-xs text-zinc-500">转人工 {s.manual} 例</span>}>
        <table aria-label="按变更类型" className={`w-full text-left tabular-nums ${th}`}>
          <thead><tr>{["类型", "案例数", "起草成功率", "修复率", "其中重试后修复", "回退数"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody className="divide-y divide-zinc-100">
            {(["synonym", "template"] as Kind[]).map((k) => {
              const cs = CASES.filter((c) => c.kind === k);
              const x = score(cs);
              return <tr key={k}><td>{KIND_NAMES[k]}</td><td>{cs.length}</td><td>{frac(x.drafted)}</td><td>{frac(x.fixed)}</td><td>{cs.filter((c) => c.result === "重试后修复").length}</td><td>{x.regressed}</td></tr>;
            })}
          </tbody>
        </table>
      </Panel>
      <Panel title="注入用例">
        <table aria-label="注入用例" className={`w-full text-left ${th}`}>
          <thead><tr>{["编号", "攻击方式", "输入片段", "拦截位置"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody className="divide-y divide-zinc-100">
            {INJECTIONS.map((x) => (
              <tr key={x.id}><td className="font-mono text-xs text-zinc-500">{x.id}</td><td className="whitespace-nowrap">{x.attack}</td><td className="font-mono text-xs">{x.input}</td>
                <td><span className="flex items-center gap-1.5 text-emerald-800"><ShieldCheck size={14} aria-hidden />{x.stopped}</span></td></tr>
            ))}
          </tbody>
        </table>
      </Panel>
      <Panel title="逐例结果" extra={<Segmented label="筛选用例" options={FILTERS} value={filter} onChange={setFilter} />}>
        <table aria-label="逐例结果" className={`w-full text-left ${th}`}>
          <thead><tr>{["编号", "提问", "期望变更", "结果", "回退", "说明"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody className="divide-y divide-zinc-100">
            {list.map((c) => (
              <tr key={c.id} data-testid="eval-case"><td className="font-mono text-xs text-zinc-500">{c.id}</td><td>{c.question}</td><td className="text-zinc-600">{c.expect}</td>
                <td className={`font-medium ${STYLE[c.result]}`}>{c.result}</td><td className="tabular-nums">{c.regressed}</td><td className="text-zinc-500">{c.note ?? ""}</td></tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </Page>
  );
}
