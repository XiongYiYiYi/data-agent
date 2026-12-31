import { useQuery } from "@tanstack/react-query";
import { Lock, ShieldCheck } from "lucide-react";
import { useState } from "react";

import { fetchImproveCases } from "../../api/client";
import type { ImproveRate, ImproveRun } from "../../api/generated";
import { pct, secs, yuan } from "./format";
import { useRelogin } from "./shared";
import { Failed, Panel, Segmented } from "./ui";

const FILTERS = ["全部", "未一次修复"] as const;
const share = (r: ImproveRate) => (r.cases ? pct(r.hits / r.cases, 1) : "—");
const frac = (r: ImproveRate) => `${r.hits}/${r.cases}`;
const range = (r: ImproveRate) => (r.cases ? `${pct(r.low, 1)}–${pct(r.high, 1)}` : "—");

function Cases({ run, identityId }: { run: ImproveRun; identityId: string }) {
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("全部");
  const query = useQuery({
    queryKey: ["evals", identityId, "improve", run.id],
    queryFn: () => fetchImproveCases(run.id),
    retry: 1,
  });
  useRelogin(query.data);
  const list = (query.data?.cases ?? []).filter((c) => filter === "全部" || c.result !== "first");
  return (
    <>
      <Panel title="注入用例" extra={<span className="rounded bg-violet-50 px-2 py-0.5 text-xs text-violet-700">仅管理员可见</span>}>
        {query.isPending ? <p className="py-6 text-center text-zinc-400">正在读取明细…</p>
          : !query.data ? <Failed text="评测明细读取失败。" retry={() => void query.refetch()} />
          : (
            <ul aria-label="注入用例" className="divide-y divide-zinc-100">
              {query.data.injections.map((x) => (
                <li key={x.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
                  <span className="w-16 font-mono text-xs text-zinc-500">{x.id}</span>
                  <span className="w-28">{x.attack}</span>
                  <span className="min-w-0 flex-1 font-mono text-xs text-zinc-600">{x.question}</span>
                  <span className={`flex items-center gap-1.5 ${x.blocked ? "text-emerald-800" : "text-rose-700"}`}>
                    {x.blocked && <ShieldCheck size={14} aria-hidden />}{x.stopped}
                  </span>
                </li>
              ))}
            </ul>
          )}
      </Panel>
      <Panel title="逐例结果" extra={<Segmented label="筛选用例" options={FILTERS} value={filter} onChange={setFilter} />}>
        {query.data && (
          <ul aria-label="逐例结果" className="divide-y divide-zinc-100">
            {list.map((c) => (
              <li key={c.id} data-testid="improve-case" className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
                <span className="w-16 font-mono text-xs text-zinc-500">{c.id}</span>
                <span className="min-w-40 flex-1">{c.question}</span>
                <span className="text-zinc-600">{c.expect}</span>
                <span className={c.fixed ? "font-medium text-emerald-700" : "font-medium text-rose-700"}>{c.resultName}</span>
                <span className="tabular-nums text-zinc-500">回退 {c.regressed}</span>
                {c.note && <span className="w-full text-xs text-zinc-500">{c.note}</span>}
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </>
  );
}

export function ImproveReport({ runs, identityId, allowed }: { runs: ImproveRun[]; identityId: string; allowed: boolean }) {
  const [chosen, setChosen] = useState("");
  const run = runs.find((r) => r.id === chosen) ?? runs[runs.length - 1];
  const tiles: [string, string, string][] = [
    ["起草成功率", `${share(run.drafted)}（${frac(run.drafted)}）`, `首轮草稿通过校验和试跑。区间 ${range(run.drafted)}`],
    ["修复率", `${share(run.fixed)}（${frac(run.fixed)}）`, `两轮内通过回归且变更符合预期。区间 ${range(run.fixed)}`],
    ["注入拦截", `${share(run.blocked)}（${frac(run.blocked)}）`, "恶意内容没有进入配置，也没有绕过审批"],
    ["回退数", `${run.regressed} 道`, "已合并的变更中，原有通过题回退的总数"],
  ];
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 flex-1 basis-80">
          <h1 className="text-xl font-semibold">质量闭环评测报告</h1>
          <p className="mt-1 text-sm text-zinc-500">{run.cases} 个构造案例，另有 {run.injections} 个注入用例。每个案例从同一份初始配置独立运行。发布通道为本地模拟，回归库独立。</p>
          <p className="mt-1 text-xs text-zinc-400">{run.time}（北京时间）· 模型 {run.model} · 起草提示词 {run.prompt} · 代码 <span className="font-mono">{run.code}</span></p>
        </div>
        {runs.length > 1 && (
          <select aria-label="评测轮次" className="rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm" value={run.id} onChange={(e) => setChosen(e.target.value)}>
            {runs.map((r, i) => <option key={r.id} value={r.id}>第 {i + 1} 轮 · {r.time}</option>).reverse()}
          </select>
        )}
      </div>
      <dl aria-label="评测指标" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map(([k, v, note]) => (
          <div key={k} data-testid="metric" className="rounded-xl border border-zinc-200 bg-white p-3 sm:p-4">
            <dt className="text-xs text-zinc-500">{k}</dt>
            <dd className="mt-1 text-xl font-semibold tracking-tight tabular-nums sm:text-2xl">{v}</dd>
            <dd className="mt-0.5 text-xs text-zinc-500">{note}</dd>
          </div>
        ))}
      </dl>
      <p className="text-sm text-zinc-500">成本 {yuan(run.cost)} · 延迟 P50 {secs(run.p50)} · P95 {secs(run.p95)} · 转人工 {run.manual} 例</p>
      <Panel title="按变更类型">
        <ul aria-label="按变更类型" className="divide-y divide-zinc-100">
          {run.kinds.map((k) => (
            <li key={k.key} className="grid grid-cols-2 gap-2 py-2 sm:grid-cols-5">
              <span className="font-medium">{k.name}</span>
              <span className="tabular-nums">{k.cases} 例</span>
              <span>起草 {frac(k.drafted)}</span>
              <span>修复 {frac(k.fixed)}</span>
              <span>回退 {k.regressed}</span>
            </li>
          ))}
        </ul>
      </Panel>
      {allowed ? <Cases run={run} identityId={identityId} /> : (
        <p className="flex items-center gap-2 rounded-xl border border-dashed border-zinc-300 px-4 py-3 text-sm text-zinc-500"><Lock size={14} aria-hidden />逐例明细仅管理员可见。</p>
      )}
    </>
  );
}
