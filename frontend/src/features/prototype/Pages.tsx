import { ChartNoAxesCombined, Lock, Search, UserRound } from "lucide-react";
import { useState } from "react";

import { ADMIN_ACCOUNT, DEMO_ACCOUNTS, METRICS, scopeOf, type Account } from "./catalog";

export function LoginPage({ onLogin }: { onLogin: (a: Account) => void }) {
  const [password, setPassword] = useState("");
  return (
    <main className="flex min-h-dvh items-center justify-center bg-zinc-50 p-4">
      <div className="w-full max-w-md space-y-6 rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm sm:p-8">
        <div>
          <div className="mb-4 inline-flex rounded-xl bg-blue-600 p-2.5 text-white"><ChartNoAxesCombined size={22} /></div>
          <h1 className="text-xl font-semibold">经营分析 Agent</h1>
          <p className="mt-1 text-sm text-zinc-500">选择一个演示账号进入。原型使用模拟数据。</p>
        </div>
        <div className="space-y-2">
          {DEMO_ACCOUNTS.map((a) => (
            <button key={a.id} type="button" onClick={() => onLogin(a)} className="flex w-full items-center gap-3 rounded-lg border border-zinc-200 px-3 py-2.5 text-left text-sm hover:border-blue-400 hover:bg-blue-50">
              <UserRound size={16} className="text-zinc-400" aria-hidden />
              <span className="font-medium">{a.name}</span>
              <span className="ml-auto text-xs text-zinc-500">{scopeOf(a)}</span>
            </button>
          ))}
        </div>
        <form
          className="space-y-2 border-t border-zinc-100 pt-5"
          onSubmit={(e) => {
            e.preventDefault();
            onLogin(ADMIN_ACCOUNT);
          }}
        >
          <label htmlFor="admin-password" className="flex items-center gap-1.5 text-sm font-medium"><Lock size={14} aria-hidden />管理员登录</label>
          <div className="flex gap-2">
            <input id="admin-password" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="原型中输入任意内容" className="min-w-0 flex-1 rounded-lg border border-zinc-300 px-3 py-2 text-sm" />
            <button type="submit" className="rounded-lg bg-zinc-900 px-4 text-sm text-white">登录</button>
          </div>
        </form>
      </div>
    </main>
  );
}

export function MetricsPage() {
  const [keyword, setKeyword] = useState("");
  const k = keyword.trim().toLowerCase();
  const list = METRICS.filter((m) => [m.name, m.definition, ...m.aliases].some((s) => s.toLowerCase().includes(k)));
  return (
    <main className="mx-auto max-w-5xl space-y-5 p-4 sm:p-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">指标字典</h1>
          <p className="mt-1 text-sm text-zinc-500">模型和分析页面使用同一份口径。时间按北京时间自然日统计。</p>
        </div>
        <label className="flex items-center gap-2 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm">
          <Search size={15} className="text-zinc-400" aria-hidden />
          <input aria-label="搜索指标" value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="搜索指标或同义词" className="outline-none" />
        </label>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        {list.map((m) => (
          <article key={m.id} className="space-y-2 rounded-xl border border-zinc-200 bg-white p-4 text-sm">
            <div className="flex items-baseline justify-between">
              <h2 className="font-semibold">{m.name}</h2>
              <span className="text-xs text-zinc-400">单位：{m.unitLabel}</span>
            </div>
            <p className="leading-6 text-zinc-600">{m.definition}</p>
            <p className="rounded bg-zinc-50 px-2 py-1 text-blue-700">{m.formula}</p>
            <div className="flex flex-wrap gap-1">
              {m.dimensions.map((d) => <span key={d} className="rounded border border-zinc-200 px-1.5 py-0.5 text-xs text-zinc-600">{d}</span>)}
            </div>
            <p className="text-xs text-zinc-400">同义词：{m.aliases.join("、")}</p>
          </article>
        ))}
      </div>
      {list.length === 0 && <p className="py-10 text-center text-sm text-zinc-400">没有找到相关指标</p>}
    </main>
  );
}

const RUNS = [
  { time: "12-30 14:32", owner: "hq", question: "近 7 天 GMV 趋势", status: "成功", ms: 2078, cost: 0.0042 },
  { time: "12-30 14:10", owner: "east", question: "华南近 7 天 GMV", status: "无权限", ms: 980, cost: 0.0018 },
  { time: "12-30 13:45", owner: "hq", question: "预测明年的利润", status: "拒答", ms: 1120, cost: 0.0021 },
  { time: "12-30 11:20", owner: "east", question: "各渠道转化率对比", status: "成功", ms: 2310, cost: 0.0046 },
  { time: "12-30 10:05", owner: "south", question: "各渠道客单价", status: "校验失败", ms: 2650, cost: 0.0051 },
  { time: "12-29 18:40", owner: "hq", question: "近 7 天访客数", status: "出错", ms: 11200, cost: 0.0019 },
  { time: "12-29 16:12", owner: "north", question: "近 30 天各品类退款率", status: "成功", ms: 2480, cost: 0.0044 },
  { time: "12-29 15:30", owner: "southwest", question: "西南近 7 天 GMV 趋势", status: "成功", ms: 1990, cost: 0.0040 },
  { time: "12-29 09:50", owner: "admin", question: "各区域 GMV 对比", status: "成功", ms: 2200, cost: 0.0043 },
];

const STATUS: Record<string, string> = {
  成功: "bg-blue-50 text-blue-700",
  无权限: "bg-violet-50 text-violet-700",
  拒答: "bg-zinc-100 text-zinc-600",
  校验失败: "bg-amber-50 text-amber-800",
  出错: "bg-rose-50 text-rose-700",
};

export function RunsPage({ account }: { account: Account }) {
  const all = account.role === "admin";
  const runs = all ? RUNS : RUNS.filter((r) => r.owner === account.id);
  const nameOf = (id: string) => [...DEMO_ACCOUNTS, ADMIN_ACCOUNT].find((a) => a.id === id)?.name;
  return (
    <main className="mx-auto max-w-5xl space-y-5 p-4 sm:p-8">
      <div>
        <h1 className="text-xl font-semibold">执行记录</h1>
        <p className="mt-1 text-sm text-zinc-500">{all ? "管理员可只读查看所有人的记录。" : "只显示你本人的记录。"}以下为预置示例。</p>
      </div>
      <div className="overflow-x-auto rounded-xl border border-zinc-200 bg-white">
        <table className="w-full text-sm whitespace-nowrap tabular-nums">
          <thead className="bg-zinc-50 text-left text-xs text-zinc-500">
            <tr>{["时间", ...(all ? ["发起人"] : []), "问题", "状态", "耗时", "成本", "版本"].map((h) => <th key={h} className="px-4 py-2.5 font-medium">{h}</th>)}</tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.time} className="border-t border-zinc-100">
                <td className="px-4 py-3 text-zinc-500">{r.time}</td>
                {all && <td className="px-4 py-3">{nameOf(r.owner)}</td>}
                <td className="px-4 py-3">{r.question}</td>
                <td className="px-4 py-3"><span className={`rounded px-2 py-0.5 text-xs ${STATUS[r.status]}`}>{r.status}</span></td>
                <td className="px-4 py-3">{(r.ms / 1000).toFixed(1)} 秒</td>
                <td className="px-4 py-3">¥{r.cost.toFixed(4)}</td>
                <td className="px-4 py-3 font-mono text-xs text-zinc-500">6db4a22</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </main>
  );
}
