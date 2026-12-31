import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";

import { fetchDictionary } from "../../api/client";
import { searchMetrics } from "./search";

export default function MetricsPage({ regionOnly }: { regionOnly: boolean }) {
  const [keyword, setKeyword] = useState("");
  const dictionary = useQuery({ queryKey: ["metrics"], queryFn: fetchDictionary, retry: 1 });
  const client = useQueryClient();
  const data = dictionary.data;
  useEffect(() => {
    // 登录失效时重新读取身份，由外层跳到登录页。
    if (data === null) void client.invalidateQueries({ queryKey: ["me"] });
  }, [client, data]);
  const time = data?.dimensions.find((d) => d.key === "time");
  const dims = new Map(data?.dimensions.map((d) => [d.key, d]));
  const list = searchMetrics(data?.metrics ?? [], keyword);

  return (
    <main className="mx-auto max-w-5xl space-y-5 p-4 sm:p-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">指标字典</h1>
          <p className="mt-1 text-sm text-zinc-500">
            模型和分析页面使用同一份口径。{time && `时间：${time.description}`}
          </p>
          {regionOnly && <p className="mt-1 text-sm text-zinc-500">当前账号只能查看本区域数据，不能按区域拆分或对比。</p>}
        </div>
        <label className="flex items-center gap-2 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm focus-within:border-blue-500">
          <Search size={15} className="text-zinc-400" aria-hidden />
          <input aria-label="搜索指标" value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="搜索指标或同义词" className="min-w-0 outline-none" />
        </label>
      </div>

      {dictionary.isPending && <p className="py-10 text-center text-sm text-zinc-400">正在读取指标…</p>}
      {(dictionary.isError || data === null) && !data && (
        <p role="alert" className="py-10 text-center text-sm text-rose-700">
          指标字典读取失败。
          <button type="button" className="underline" onClick={() => void dictionary.refetch()}>重试</button>
        </p>
      )}
      <div className="grid gap-3 md:grid-cols-2">
        {list.map((m) => (
          <article key={m.key} className="space-y-2 rounded-xl border border-zinc-200 bg-white p-4 text-sm">
            <div className="flex items-baseline justify-between">
              <h2 className="font-semibold">{m.name}</h2>
              <span className="text-xs text-zinc-400">单位：{m.unitLabel}</span>
            </div>
            <p className="leading-6 text-zinc-600">{m.description}</p>
            <p className="rounded bg-zinc-50 px-2 py-1 text-blue-700">{m.formula}</p>
            <ul aria-label="可拆维度" className="flex flex-wrap gap-1">
              {m.dimensions.map((d) => (
                <li key={d} title={dims.get(d)?.description} className="rounded border border-zinc-200 px-1.5 py-0.5 text-xs text-zinc-600">
                  {dims.get(d)?.name ?? d}
                </li>
              ))}
            </ul>
            {m.aliases.length > 0 && <p className="text-xs text-zinc-400">同义词：{m.aliases.join("、")}</p>}
          </article>
        ))}
      </div>
      {data && list.length === 0 && <p className="py-10 text-center text-sm text-zinc-400">没有找到相关指标</p>}
      {data && <p className="text-xs text-zinc-400">口径版本 <span className="font-mono">{data.version}</span></p>}
    </main>
  );
}
