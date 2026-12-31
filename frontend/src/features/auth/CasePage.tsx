import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { fetchDemoCase, fetchDemoCases } from "../../api/demo";

export function CaseListPage() {
  const cases = useQuery({ queryKey: ["demo-cases"], queryFn: fetchDemoCases });
  return (
    <main className="mx-auto min-h-dvh max-w-3xl space-y-6 bg-zinc-50 p-4 text-zinc-900 sm:p-8">
      <div>
        <Link to="/login" className="text-sm text-blue-700 underline">
          返回登录
        </Link>
        <h1 className="mt-3 text-2xl font-semibold">预置案例</h1>
        <p className="mt-1 text-sm text-zinc-500">
          这些案例来自默认模拟数据的查询结果，不调用模型。提问额度用完后仍可查看。
        </p>
      </div>
      {cases.isPending && <p className="text-sm text-zinc-400">正在加载…</p>}
      {cases.isError && (
        <p role="alert" className="text-sm text-rose-700">
          无法读取预置案例。
        </p>
      )}
      <ul className="space-y-3">
        {(cases.data?.items ?? []).map((item) => (
          <li key={item.id}>
            <Link
              to={`/cases/${encodeURIComponent(item.id)}`}
              className="block rounded-xl border border-zinc-200 bg-white p-4 hover:border-blue-400"
            >
              <p className="font-medium">{item.title}</p>
              <p className="mt-1 text-sm text-zinc-500">{item.question}</p>
            </Link>
          </li>
        ))}
      </ul>
    </main>
  );
}

export function CasePage() {
  const { caseId } = useParams();
  const detail = useQuery({
    queryKey: ["demo-case", caseId],
    queryFn: () => fetchDemoCase(caseId ?? ""),
    enabled: Boolean(caseId),
  });
  const item = detail.data;
  return (
    <main className="mx-auto min-h-dvh max-w-3xl space-y-6 bg-zinc-50 p-4 text-zinc-900 sm:p-8">
      <Link to="/cases" className="text-sm text-blue-700 underline">
        返回案例列表
      </Link>
      {detail.isPending && <p className="text-sm text-zinc-400">正在加载…</p>}
      {detail.isError && (
        <p role="alert" className="text-sm text-rose-700">
          没有这个预置案例。
        </p>
      )}
      {item && (
        <article className="space-y-4 rounded-xl border border-zinc-200 bg-white p-5">
          <h1 className="text-xl font-semibold">{item.title}</h1>
          <p className="text-sm text-zinc-500">{item.question}</p>
          <p>{item.conclusion}</p>
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-zinc-200 text-zinc-500">
                {item.columns.map((column) => (
                  <th key={column} className="py-2 pr-3 font-medium">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {item.rows.map((row) => (
                <tr key={row.join("-")} className="border-b border-zinc-100">
                  {row.map((cell, index) => (
                    <td key={`${row[0]}-${index}`} className="py-2 pr-3 tabular-nums">
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </article>
      )}
    </main>
  );
}
