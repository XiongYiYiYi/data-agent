import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { fetchDictionary, fetchIdentities } from "../../api/client";
import type { IdentityResponse, RunDetail, RunSummary, StoredQuery } from "../../api/generated";
import { ApiError, fetchRun, fetchRuns } from "../../api/workbench";
import {
  columnLabel, costText, durationText, EVENT_STATUS, eventLabel, eventNote, intentLabel, jsonText, KIND,
  queryFacts, queryTable, reasonText, scopeLabel, shortVersion, STATUS, timeText, type Names,
} from "./format";

const PAGE_SIZE = 20;
const PREVIEW_ROWS = 20;
const POLL_MS = 2000;

type Status = RunSummary["status"];

const button = "flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm hover:bg-zinc-50 disabled:opacity-40";
const panel = "rounded-xl border border-zinc-200 bg-white";
const code = "max-h-80 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-zinc-900 p-3 font-mono text-[11px] leading-5 text-zinc-100";

const statusOf = (error: unknown) => (error instanceof ApiError ? error.status : 0);
const retry = (count: number, error: unknown) => count < 1 && ![401, 403, 422].includes(statusOf(error));

function useSessionGuard(error: unknown) {
  const client = useQueryClient();
  useEffect(() => {
    // 登录失效时重新读取身份，由外层跳到登录页。
    if (statusOf(error) === 401) void client.invalidateQueries({ queryKey: ["me"] });
  }, [client, error]);
}

function Badge({ status }: { status: string }) {
  const s = STATUS[status] ?? { label: status, style: "bg-zinc-100 text-zinc-600" };
  return <span className={`rounded px-2 py-0.5 text-xs whitespace-nowrap ${s.style}`}>{s.label}</span>;
}

function Failure({ text, onRetry }: { text: string; onRetry: () => void }) {
  return (
    <p role="alert" className="py-10 text-center text-sm text-rose-700">
      {text}<button type="button" className="ml-1 underline" onClick={onRetry}>重试</button>
    </p>
  );
}

const Loading = () => <p className="py-10 text-center text-sm text-zinc-400">正在读取执行记录…</p>;

function RunList({ me, owner }: { me: IdentityResponse; owner: Names }) {
  const [params, setParams] = useSearchParams();
  const admin = me.role === "admin";
  const page = Math.min(10000, Math.max(1, Math.floor(Number(params.get("page"))) || 1));
  const raw = params.get("status") ?? "";
  const status = Object.hasOwn(STATUS, raw) ? (raw as Status) : undefined;
  const list = useQuery({
    queryKey: ["runs", me.id, "list", page, status],
    queryFn: () => fetchRuns(page, PAGE_SIZE, status),
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "running") ? POLL_MS : false),
    retry,
  });
  useSessionGuard(list.error);

  const go = (next: number, filter: string | undefined = status) => {
    const search: Record<string, string> = {};
    if (filter) search.status = filter;
    if (next > 1) search.page = String(next);
    setParams(search);
  };
  const data = list.data;
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const suffix = params.size ? `?${params}` : "";

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">执行记录</h1>
          <p className="mt-1 text-sm text-zinc-500">{admin ? "管理员可只读查看所有人的记录。" : "只显示你本人的记录。"}时间为北京时间，成本按固定单价估算。</p>
        </div>
        <div className="flex gap-2">
          <select aria-label="按状态筛选" value={status ?? ""} onChange={(e) => go(1, e.target.value)} className="rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm">
            <option value="">全部状态</option>
            {Object.entries(STATUS).map(([k, s]) => <option key={k} value={k}>{s.label}</option>)}
          </select>
          <button type="button" className={button} onClick={() => void list.refetch()}>
            <RefreshCw size={14} className={list.isFetching ? "animate-spin" : ""} aria-hidden />刷新
          </button>
        </div>
      </div>

      {list.isPending && <Loading />}
      {list.isError && <Failure text="执行记录读取失败。" onRetry={() => void list.refetch()} />}
      {data && data.items.length === 0 && (
        <p className="py-10 text-center text-sm text-zinc-400">{page > 1 ? "这一页没有记录" : status ? "没有符合条件的执行记录" : "还没有执行记录"}</p>
      )}
      {data && data.items.length > 0 && (
        <div className={`overflow-x-auto ${panel} ${list.isPlaceholderData ? "opacity-60" : ""}`}>
          <table aria-label="执行记录列表" className="w-full text-sm whitespace-nowrap tabular-nums">
            <thead className="bg-zinc-50 text-left text-xs text-zinc-500">
              <tr>{["时间", ...(admin ? ["发起人"] : []), "问题", "状态", "耗时", "成本", "版本"].map((h) => <th key={h} className="px-4 py-2.5 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody>
              {data.items.map((r) => (
                <tr key={r.runId} className="border-t border-zinc-100 hover:bg-zinc-50">
                  <td className="px-4 py-3 text-zinc-500">{timeText(r.startedAt)}</td>
                  {admin && <td className="px-4 py-3">{owner(r.userId)}</td>}
                  <td className="w-full max-w-0 min-w-48 px-4 py-3">
                    <Link to={`/runs/${encodeURIComponent(r.runId)}${suffix}`} title={r.question} className="block truncate text-blue-700 hover:underline">{r.question}</Link>
                  </td>
                  <td className="px-4 py-3"><Badge status={r.status} /></td>
                  <td className="px-4 py-3">{durationText(r.durationMs)}</td>
                  <td className="px-4 py-3">{r.status === "running" ? "—" : costText(r.cost)}</td>
                  <td title={r.codeVersion} className="px-4 py-3 font-mono text-xs text-zinc-500">{shortVersion(r.codeVersion)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && (data.total > 0 || page > 1) && (
        <nav aria-label="分页" className="flex items-center justify-between text-sm text-zinc-500 tabular-nums">
          <span>共 {data.total} 条，第 {page} / {Math.max(pages, page)} 页</span>
          <div className="flex gap-2">
            <button type="button" className={button} disabled={page <= 1} onClick={() => go(Math.min(page - 1, pages))}>上一页</button>
            <button type="button" className={button} disabled={page >= pages} onClick={() => go(page + 1)}>下一页</button>
          </div>
        </nav>
      )}
    </>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className={`${panel} space-y-3 p-5 text-sm`}>
      <h2 className="font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid gap-x-8 gap-y-2 sm:grid-cols-2">
      {items.map(([k, v], i) => (
        <div key={i} className="grid grid-cols-[5.5rem_1fr] gap-3">
          <dt className="text-zinc-500">{k}</dt>
          <dd className="min-w-0 break-words tabular-nums">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const Mono = ({ children }: { children: ReactNode }) => <span className="font-mono text-xs break-all">{children}</span>;

interface Labels {
  name: Names;
  unit: (key: string) => string | undefined;
  value: (dim: string, v: string) => string;
}

function QueryBlock({ query, labels: { name, unit, value } }: { query: StoredQuery; labels: Labels }) {
  const { columns, rows, truncated } = queryTable(query.result);
  const [all, setAll] = useState(false);
  return (
    <div className="space-y-4">
      <Facts items={[...queryFacts(query.querySpec, query.result, name, value), ["数据截至", query.dataAsOf], ["口径版本", <Mono>{query.semanticVersion}</Mono>]]} />
      <div className="space-y-2">
        <h3 className="text-xs font-semibold text-zinc-500">
          原始结果（共 {rows.length} 行{truncated && "，结果已截断"}{!all && rows.length > PREVIEW_ROWS && `，只显示前 ${PREVIEW_ROWS} 行`}）
        </h3>
        {rows.length > 0 && (
          <div className="overflow-x-auto rounded-lg border border-zinc-100">
            <table aria-label="原始结果" className="w-full text-xs whitespace-nowrap tabular-nums">
              <thead className="bg-zinc-50 text-left text-zinc-500">
                <tr>{columns.map((c) => <th key={c} title={c} className="px-3 py-2 font-medium">{columnLabel(c, name, unit(c.split("__")[0]))}</th>)}</tr>
              </thead>
              <tbody>
                {(all ? rows : rows.slice(0, PREVIEW_ROWS)).map((row, i) => (
                  <tr key={i} className="border-t border-zinc-100">
                    {columns.map((c) => <td key={c} className="px-3 py-1.5">{row[c] === null || row[c] === undefined ? "—" : String(row[c])}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {rows.length > PREVIEW_ROWS && (
          <button type="button" className="text-xs text-blue-700 hover:underline" onClick={() => setAll(!all)}>{all ? "收起" : `显示全部 ${rows.length} 行`}</button>
        )}
      </div>
      <div className="space-y-2">
        <h3 className="text-xs font-semibold text-zinc-500">结构化查询</h3>
        <pre className={code} data-testid="run-query-spec">{jsonText(query.querySpec)}</pre>
      </div>
      <div className="space-y-2">
        <h3 className="text-xs font-semibold text-zinc-500">生成的 SQL</h3>
        <pre className={code} data-testid="run-query-sql">{query.sqlText}</pre>
      </div>
    </div>
  );
}

function Detail({ run, me, owner, labels }: { run: RunDetail; me: IdentityResponse; owner: Names; labels: Labels }) {
  const running = run.status === "running";
  const facts: [string, ReactNode][] = [
    ["开始时间", timeText(run.startedAt)],
    ["耗时", durationText(run.durationMs)],
    ["成本", running ? "结束后统计" : `${costText(run.cost)}（${run.tokens} token）`],
    ["意图", intentLabel(run.intent)],
    ["数据范围", scopeLabel(run.scope)],
    ["模型", run.model],
    ["代码版本", <Mono>{run.codeVersion}</Mono>],
    ["提示词版本", <Mono>{run.promptVersion}</Mono>],
    ["执行编号", <Mono>{run.runId}</Mono>],
    ["会话编号", <Mono>{run.threadId}</Mono>],
  ];
  if (me.role === "admin") facts.unshift(["发起人", owner(run.userId)]);
  const reason = run.rejectReason ? reasonText(run.rejectReason) : run.status === "failed" ? "执行意外中断，没有记录具体原因" : null;

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 items-baseline gap-3">
          <h1 className="min-w-0 text-xl font-semibold break-words">{run.question}</h1>
          <Badge status={run.status} />
        </div>
        {run.userId === me.id && <Link to={`/ask/${encodeURIComponent(run.threadId)}`} className={button}>打开会话</Link>}
      </div>
      <Section title="概况">
        {reason && <p className="rounded-lg bg-zinc-50 px-3 py-2 break-words text-zinc-700">原因：{reason}</p>}
        <Facts items={facts} />
      </Section>
      <Section title="执行步骤">
        {run.events.length === 0 ? (
          <p className="text-zinc-400">{running ? "还没有完成的步骤。" : "没有记录到步骤。"}</p>
        ) : (
          <>
            <p className="text-xs text-zinc-400">按完成先后排列，外层步骤排在它包含的调用之后，耗时也包含这些调用。</p>
            <ol className="divide-y divide-zinc-100">
              {run.events.map((e) => {
                // 用户停止时被打断的步骤也记为 error，这里不算作出错。
                const stopped = run.status === "cancelled" && e.detail.error === "CancelledError";
                const s = stopped ? { label: "已停止", style: "text-zinc-500" } : (EVENT_STATUS[e.status] ?? { label: e.status, style: "" });
                const note = eventNote(stopped ? { ...e.detail, error: undefined } : e.detail, labels.name);
                const failedQuery = e.kind === "query" && e.status !== "ok" && e.detail.query && typeof e.detail.query === "object" ? (e.detail.query as Record<string, unknown>) : null;
                return (
                  <li key={e.stepNo} className="py-2">
                    <div className="flex items-baseline gap-3">
                      <span className="w-6 shrink-0 text-xs text-zinc-400 tabular-nums">{e.stepNo}</span>
                      <span className="w-10 shrink-0 rounded bg-zinc-100 text-center text-xs leading-5 text-zinc-600">{KIND[e.kind] ?? e.kind}</span>
                      <div className="min-w-0 flex-1">
                        <span title={e.name} className="font-medium">{eventLabel(e.name)}</span>
                        {note && <span className="ml-3 text-xs break-words text-zinc-500">{note}</span>}
                      </div>
                      <span className={`shrink-0 text-xs ${s.style}`}>{s.label}</span>
                      <span className="w-20 shrink-0 text-right text-xs text-zinc-500 tabular-nums">{durationText(e.durationMs)}</span>
                    </div>
                    {failedQuery && <pre className={`${code} mt-2 ml-9`}>{jsonText(failedQuery, true)}</pre>}
                  </li>
                );
              })}
            </ol>
          </>
        )}
      </Section>
      <Section title="查询">
        {run.queries.length === 0 && <p className="text-zinc-400">{running ? "还没有完成的查询。" : "这次执行没有产生查询结果。"}</p>}
        {run.queries.map((q) => <QueryBlock key={q.queryId} query={q} labels={labels} />)}
      </Section>
    </>
  );
}

function RunView({ runId, me, owner }: { runId: string; me: IdentityResponse; owner: Names }) {
  const [params] = useSearchParams();
  const run = useQuery({
    queryKey: ["runs", me.id, "detail", runId],
    queryFn: () => fetchRun(runId),
    refetchInterval: (q) => (q.state.data?.status === "running" ? POLL_MS : false),
    retry,
  });
  useSessionGuard(run.error);
  // 字典只用来把编号换成中文名，读不到时直接显示编号。
  const dictionary = useQuery({ queryKey: ["metrics"], queryFn: fetchDictionary, retry: 1 });
  const dims = new Map(dictionary.data?.dimensions.map((d) => [d.key, d]));
  const metrics = new Map(dictionary.data?.metrics.map((m) => [m.key, m]));
  const labels: Labels = {
    name: (k) => (metrics.get(k) ?? dims.get(k))?.name ?? k,
    unit: (k) => metrics.get(k)?.unit,
    value: (dim, v) => {
      const values = dims.get(dim)?.values ?? {};
      return Object.hasOwn(values, v) ? values[v] : v;
    },
  };
  const denied = [403, 422].includes(statusOf(run.error));

  return (
    <>
      <Link to={`/runs${params.size ? `?${params}` : ""}`} className="inline-flex items-center gap-1 text-sm text-zinc-500 hover:text-zinc-900">
        <ArrowLeft size={14} aria-hidden />返回列表
      </Link>
      {run.isPending && <Loading />}
      {denied && <p role="alert" className="py-10 text-center text-sm text-zinc-600">这条执行记录不存在，或你无权查看。</p>}
      {run.isError && !denied && <Failure text="执行记录读取失败。" onRetry={() => void run.refetch()} />}
      {run.data && !denied && <Detail run={run.data} me={me} owner={owner} labels={labels} />}
    </>
  );
}

export default function RunsPage({ identity }: { identity: IdentityResponse }) {
  const { runId } = useParams();
  const accounts = useQuery({ queryKey: ["identities"], queryFn: fetchIdentities, enabled: identity.role === "admin" });
  const owners = new Map([...(accounts.data ?? []), identity].map((a) => [a.id, a.displayName]));
  const owner = (id: string) => owners.get(id) ?? id;
  return (
    <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-8">
      {runId ? <RunView runId={runId} me={identity} owner={owner} /> : <RunList me={identity} owner={owner} />}
    </main>
  );
}
