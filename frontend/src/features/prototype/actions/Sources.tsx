import { useState } from "react";

import { Basis, Conclusion, Decomposition, EvidenceList, Process } from "../attribution/AttrCard";
import { change, money, rangeText, show, tone } from "../attribution/calc";
import { Panel } from "../attribution/ui";
import { analysisOf, eventTitle, visible } from "./model";
import { Back, Missing, Suggest } from "./parts";
import { ROOT } from "./rules";
import { useStore } from "./store";

export function EventDetail({ id }: { id: string }) {
  const { world, account } = useStore();
  const e = world.events.find((x) => x.id === id && visible(account, x.region));
  const back = <Back to={`${ROOT}/anomalies`}>返回异常列表</Back>;
  if (!e) return <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-8">{back}<Missing what="这个异常" /></main>;
  const a = analysisOf(e, account);
  const tiles = [["基期", show(e.base, e.metric)], ["本期", show(e.now, e.metric)], ["变化", change(e.now, e.base, e.metric)], [e.metric === "refund_rate" ? "多退金额" : "减少金额", money(e.impact)]];
  return (
    <main className="mx-auto max-w-4xl space-y-5 p-4 sm:p-8">
      {back}
      <div>
        <h1 className="text-xl font-semibold">{eventTitle(e)}</h1>
        <p className="mt-1 text-sm text-zinc-500">巡检窗口 {rangeText(e.from, e.to)}</p>
      </div>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {tiles.map(([k, v], i) => (
          <div key={k} className="rounded-xl border border-zinc-200 bg-white px-4 py-3">
            <dt className="text-xs text-zinc-500">{k}</dt>
            <dd className={`mt-1 font-semibold tabular-nums ${i === 2 ? tone(e.now - e.base, e.metric) : ""}`}>{v}</dd>
          </div>
        ))}
      </dl>
      <Panel title="归因结果">
        <div className="space-y-5">
          <Basis a={a} /><Conclusion a={a} /><Suggest story={e} source="异常详情" /><Decomposition a={a} /><EvidenceList a={a} /><Process a={a} />
        </div>
      </Panel>
    </main>
  );
}

/** 工作台里的归因卡片，只演示创建任务入口。 */
export function Chat() {
  const { world, account } = useStore();
  const all = world.events.filter((e) => visible(account, e.region) && !e.id.startsWith("later")).map((e) => ({ e, a: analysisOf(e, account) }));
  const [picked, setPicked] = useState(all[0].e.id);
  const { e, a } = all.find((x) => x.e.id === picked) ?? all[0];
  return (
    <div className="flex h-full min-h-0 flex-col md:flex-row">
      <aside aria-label="示例会话" className="shrink-0 border-b border-zinc-200 bg-white p-2 md:w-64 md:border-r md:border-b-0">
        <p className="px-2 py-1.5 text-xs text-zinc-500">示例会话</p>
        <div className="flex gap-1 overflow-x-auto md:flex-col">
          {all.map((x) => (
            <button key={x.e.id} type="button" aria-pressed={x.e.id === e.id} onClick={() => setPicked(x.e.id)} className={`shrink-0 rounded-md px-2 py-1.5 text-left text-sm md:truncate ${x.e.id === e.id ? "bg-zinc-100 font-medium" : "text-zinc-600 hover:bg-zinc-50"}`}>
              <span className="md:hidden">{x.e.cause}</span><span className="hidden md:inline">{x.e.region} {x.e.target} · {x.e.cause}</span>
            </button>
          ))}
        </div>
      </aside>
      <div key={e.id} data-scroll className="min-h-0 flex-1 overflow-y-auto">
        <main className="mx-auto max-w-3xl space-y-3 p-3 sm:p-6">
          <div className="flex justify-end"><p className="max-w-[85%] rounded-2xl rounded-br-sm bg-zinc-900 px-4 py-2 text-[15px] leading-6 text-white">{a.question}</p></div>
          <article data-testid="turn" className="space-y-5 rounded-xl border border-zinc-200 bg-white p-4 shadow-xs sm:p-5">
            <Basis a={a} /><Conclusion a={a} /><Suggest story={e} source="归因卡片" /><Decomposition a={a} /><EvidenceList a={a} /><Process a={a} />
          </article>
        </main>
      </div>
    </div>
  );
}
