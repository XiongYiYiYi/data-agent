// 行动任务的展示格式和数据读取。结论和数值全部由后端计算。

import { useMutation, useMutationState, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { fetchCandidates, fetchTask, fetchTasks, operate, type TaskOp, type TaskSource } from "../../api/tasks";
import type { Effect, EffectTrend, Task, TaskCandidate, TaskList } from "../../api/generated";
import { ApiError } from "../../api/workbench";
import { addDays, pct, span } from "./attribution";
import { newId } from "./model";

export type Status = Task["status"];
export type Verdict = Effect["verdict"];
type Plan = Pick<TaskCandidate, "action" | "actionName" | "region" | "target" | "objectType"> & { params: TaskCandidate["params"] };

export const button = "inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm whitespace-nowrap hover:bg-zinc-50 disabled:opacity-40";
export const primary = "inline-flex items-center justify-center gap-1.5 rounded-lg bg-zinc-900 px-3 py-1.5 text-sm whitespace-nowrap text-white hover:bg-zinc-700 disabled:opacity-40";
export const field = "max-w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";
export const link = "text-blue-700 hover:underline";
export const page = "mx-auto max-w-6xl space-y-5 p-4 sm:p-8";

export const STATUSES: Record<Status, { name: string; style: string; note: string }> = {
  pending: { name: "待确认", style: "bg-amber-50 text-amber-800 ring-amber-200", note: "创建任务" },
  doing: { name: "执行中", style: "bg-sky-50 text-sky-800 ring-sky-200", note: "确认执行，已写入干预事件" },
  checking: { name: "待验证", style: "bg-indigo-50 text-indigo-800 ring-indigo-200", note: "收到新数据，开始观察" },
  done: { name: "已出结果", style: "bg-zinc-50 text-zinc-800 ring-zinc-300", note: "完成效果验证" },
  archived: { name: "已存档", style: "bg-zinc-100 text-zinc-600 ring-zinc-200", note: "审核通过并存档" },
  rejected: { name: "已驳回", style: "bg-zinc-100 text-zinc-500 ring-zinc-200", note: "驳回任务" },
};
export const FLOW: Status[] = ["pending", "doing", "checking", "done", "archived"];

export const VERDICTS: Record<Verdict, { name: string; style: string }> = {
  effective: { name: "有效", style: "bg-emerald-600 text-white" },
  ineffective: { name: "无效", style: "bg-rose-600 text-white" },
  inconclusive: { name: "无法判断", style: "bg-zinc-500 text-white" },
};

export const shortId = (id: string) => id.slice(0, 6);
export const taskPath = (id: string) => `/tasks/${encodeURIComponent(id)}`;
export const titleOf = (t: Pick<Plan, "actionName" | "region" | "target">) => `${t.actionName}：${t.region} ${t.target}`;
export const targetOf = (t: Pick<Plan, "region" | "target" | "objectType">) => `${t.region} ${t.target}（${t.objectType === "channel" ? "渠道" : "商品"}）`;

const num = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
const cents = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const yuan = (v: string) => `¥${cents.format(Number(v))}`;

export function actionText({ action, actionName, region, target, params: p }: Plan) {
  const who = `${region} ${target}`;
  if (action === "restock") return p?.quantity ? `为${who}补货 ${num.format(p.quantity)} 件` : `为${who}补货`;
  if (action === "adjust_budget") return p?.budgetBefore && p.budgetTarget ? `把${who}的日预算从 ${yuan(p.budgetBefore)} 恢复到 ${yuan(p.budgetTarget)}` : `恢复${who}的投放预算`;
  return action === "investigate_quality" ? `排查${who}的质量问题` : actionName;
}

export const isRefund = (t: Pick<Task, "metric">) => t.metric === "refund_rate";
export const amount = (v: number | null, refund: boolean) => (v === null ? "无数据" : refund ? pct(v) : num.format(v));

/** 以百分点表示的变化。 */
export function pp(v: number | null, short = false) {
  if (v === null) return "—";
  const text = (Math.abs(v) * 100).toFixed(1);
  const sign = Number(text) === 0 ? "" : v > 0 ? "+" : "-";
  return `${sign}${text}${short ? "pp" : " 个百分点"}`;
}

export const between = (from: string, to: string) => span(from, to) - 1;
export const open = (t: Task) => t.status === "doing" || t.status === "checking";
export const observed = (t: Task, today: string) => (t.post ? Math.min(t.days, Math.max(0, between(t.post.start, today))) : 0);
export const tooLate = (t: { days: number }, list?: TaskList) => !!list && list.remainingDays < t.days;
export const estimate = (today: string, days: number) => ({ start: today, end: addDays(today, days - 1), due: addDays(today, days) });

export function progress(t: Task, today: string) {
  if (t.status === "pending") return "等待确认";
  if (t.status === "rejected") return "未执行";
  if (t.status === "doing") return "已写入干预，等待新数据";
  if (t.status === "checking") return `已观察 ${observed(t, today)}/${t.days} 天`;
  if (!t.effect) return "没有验证记录";
  return t.effect.net === null ? "缺少判定条件" : `净变化 ${pp(t.effect.net, true)}`;
}

/** 计数类折算成相对正常日均的指数，便于比较规模不同的两组。 */
export function trendData(trend: EffectTrend, days: number) {
  const a = trend.treatedNormal ? trend.treatedNormal / days : 0;
  const b = trend.controlNormal ? trend.controlNormal / days : 0;
  const scale = (v: number | null, base: number) => (v === null ? null : a && base ? (v / base) * 100 : v);
  return { indexed: a > 0, points: trend.points.map((p) => ({ day: p.day.slice(5), treated: scale(p.treated, a), control: scale(p.control, b) })) };
}

export const retry = (count: number, error: unknown) => !(error instanceof ApiError && error.status < 500) && count < 1;
export const errorText = (error: unknown, fallback = "操作没有成功，请稍后重试。") => (error instanceof ApiError ? error.message : fallback);

export const tasksKey = (userId: string) => ["workbench", userId, "tasks"];
const statusOf = (error: unknown) => (error instanceof ApiError ? error.status : 0);
// 时钟由管理员在别处推进，停留在页面上时定时刷新。
export const POLL = 15000;

export function useRelogin(error: unknown) {
  const client = useQueryClient();
  useEffect(() => {
    // 登录失效时重新读取身份，由外层跳到登录页。
    if (statusOf(error) === 401) void client.invalidateQueries({ queryKey: ["me"] });
  }, [client, error]);
}

export function useTasks(userId: string, enabled = true, poll = false) {
  const query = useQuery({ queryKey: [...tasksKey(userId), "list"], queryFn: fetchTasks, retry, enabled, refetchInterval: poll ? POLL : false });
  useRelogin(query.error);
  return query;
}

export function useTask(userId: string, id: string | null, poll = false) {
  const query = useQuery({ queryKey: [...tasksKey(userId), "one", id], queryFn: () => fetchTask(id!), retry, enabled: !!id, refetchInterval: poll ? POLL : false });
  useRelogin(query.error);
  return query;
}

export function useCandidates(userId: string, source: TaskSource) {
  const query = useQuery({ queryKey: [...tasksKey(userId), "candidates", source], queryFn: () => fetchCandidates(source), retry });
  useRelogin(query.error);
  return query;
}

// 放在组件之外，离开页面再回来也沿用原来的键。
const keys = new Map<string, { mark: string; key: string }>();

/**
 * 同一范围内的同一份请求在成功前重试时沿用同一个幂等键。
 * done 和 failed 在离开页面后仍会执行，返回的 Promise 结束前保持提交中。
 */
export function useIdempotent<I, O>(scope: string, send: (input: I, key: string) => Promise<O>, done: (out: O) => unknown, failed?: (error: Error) => unknown) {
  const mutationKey = ["task-write", scope];
  const mutation = useMutation({
    mutationKey,
    mutationFn: (input: I) => {
      const mark = JSON.stringify(input);
      let held = keys.get(scope);
      if (held?.mark !== mark) keys.set(scope, (held = { mark, key: newId() }));
      return send(input, held.key);
    },
    onSuccess: async (out) => {
      keys.delete(scope);
      await done(out);
    },
    onError: async (error) => {
      await failed?.(error);
    },
  });
  useRelogin(mutation.error);
  const running = useMutationState({ filters: { mutationKey, status: "pending" }, select: (m) => m.state.variables as I });
  return { mutate: mutation.mutate, reset: mutation.reset, data: mutation.data, error: mutation.error, isPending: mutation.isPending || running.length > 0, variables: running[0] ?? mutation.variables };
}

export const forget = (scope: string) => void keys.delete(scope);

/** 这个范围内是否有结果未知的请求。 */
export const unsettled = (scope: string, input: unknown) => keys.get(scope)?.mark === JSON.stringify(input);

export function useSaved(userId: string) {
  const client = useQueryClient();
  const refresh = () => client.invalidateQueries({ queryKey: tasksKey(userId) });
  const save = (t: Task) => {
    client.setQueryData([...tasksKey(userId), "one", t.id], t);
    return refresh();
  };
  return { refresh, save };
}

export function useOperate(userId: string, id: string) {
  const { refresh, save } = useSaved(userId);
  return useIdempotent(`${userId}:${id}`, (op: TaskOp, key) => operate(id, op, key), save, (error) => {
    // 版本过期时读回最新状态。
    if (statusOf(error) === 409) return refresh();
  });
}
