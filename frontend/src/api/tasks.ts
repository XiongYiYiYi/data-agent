import type { Advance, ClockState, EffectTrend, LatestPatrol, Task, TaskCandidates, TaskList } from "./generated";
import { call } from "./workbench";

const id = encodeURIComponent;

/** 创建任务的来源，三选一。 */
export type TaskSource = { eventId: string } | { runId: string } | { parentId: string };

/** 写操作必须带幂等键，同一次操作重试时沿用同一个值。 */
function post<T>(path: string, body: object, key: string) {
  return call<T>(path, { method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key }, body: JSON.stringify(body) });
}

export const fetchTasks = () => call<TaskList>("/api/tasks");
export const fetchTask = (taskId: string) => call<Task>(`/api/tasks/${id(taskId)}`);
export const fetchTrend = (taskId: string) => call<EffectTrend>(`/api/tasks/${id(taskId)}/trend`);

export function fetchCandidates(source: TaskSource) {
  const query = "eventId" in source ? `event_id=${id(source.eventId)}` : "runId" in source ? `run_id=${id(source.runId)}` : `parent_id=${id(source.parentId)}`;
  return call<TaskCandidates>(`/api/task-candidates?${query}`);
}

export const createTask = (source: TaskSource, evidenceId: string, key: string) => post<Task>("/api/tasks", { ...source, evidenceId }, key);

export type TaskOp =
  | { op: "confirm" | "reanalyze"; version: number }
  | { op: "reject"; version: number; reason: string | null }
  | { op: "archive"; version: number; note: string };

export function operate(taskId: string, { op, ...body }: TaskOp, key: string) {
  return post<Task>(`/api/tasks/${id(taskId)}/${op}`, body, key);
}

export const fetchClock = () => call<ClockState>("/api/clock");
export const advanceClock = (days: number, key: string) => post<Advance>("/api/clock/advance", { days }, key);
export const fetchLatestPatrol = () => call<LatestPatrol>("/api/patrols/latest");
