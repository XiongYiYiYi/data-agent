import type {
  AnomalyDetail,
  AnomalyList,
  AttrOptions,
  PatrolCreated,
  Feedback,
  FeedbackBody,
  RunDetail,
  RunPage,
  RunSummary,
  StopResponse,
  StoredQuery,
  ThreadActivity,
  ThreadPage,
  ThreadSnapshot,
} from "./generated";

/** 带状态码的接口错误，message 可直接展示。 */
export class ApiError extends Error {
  readonly status: number;
  /** 挡住本次创建的已有任务。 */
  readonly taskId: string | null;

  constructor(status: number, message: string, taskId: string | null = null) {
    super(message);
    this.status = status;
    this.taskId = taskId;
  }
}

async function failure(response: Response): Promise<ApiError> {
  let detail = `请求失败（${response.status}），请稍后重试。`;
  let taskId: string | null = null;
  try {
    const body = (await response.json()) as { detail?: unknown; taskId?: unknown };
    if (typeof body.detail === "string") detail = body.detail;
    if (typeof body.taskId === "string") taskId = body.taskId;
  } catch {
    // 代理返回的错误页不是 JSON，沿用默认提示。
  }
  return new ApiError(response.status, detail, taskId);
}

export async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) throw await failure(response);
  return (await response.json()) as T;
}

const id = encodeURIComponent;

export const fetchThreads = (page: number, pageSize: number) =>
  call<ThreadPage>(`/api/threads?page=${page}&page_size=${pageSize}`);

export const fetchConversation = (threadId: string) => call<ThreadSnapshot>(`/api/threads/${id(threadId)}`);

export const fetchActivity = (threadId: string) => call<ThreadActivity>(`/api/threads/${id(threadId)}/turns`);

export const stopRun = (threadId: string) => call<StopResponse>(`/api/threads/${id(threadId)}/stop`, { method: "POST" });

export const fetchQueryResult = (queryId: string) => call<StoredQuery>(`/api/query-results/${id(queryId)}`);

/** 问答流程的执行记录，最近的在前。可见范围由服务端决定。 */
export function fetchRuns(page: number, pageSize: number, status?: RunSummary["status"]) {
  const params = new URLSearchParams({ flow: "ask", page: String(page), page_size: String(pageSize) });
  if (status) params.set("status", status);
  return call<RunPage>(`/api/runs?${params}`);
}

export const fetchRun = (runId: string) => call<RunDetail>(`/api/runs/${id(runId)}`);

export function saveFeedback(runId: string, rating: FeedbackBody["rating"]) {
  const body: FeedbackBody = { rating };
  return call<Feedback>(`/api/runs/${id(runId)}/feedback`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const fetchAnomalies = () => call<AnomalyList>("/api/anomalies");

export const fetchAnomaly = (eventId: string) => call<AnomalyDetail>(`/api/anomalies/${id(eventId)}`);

export const rerunPatrol = () => call<PatrolCreated>("/api/patrols", { method: "POST" });

export const fetchAttrOptions = () => call<AttrOptions>("/api/attribution/options");

export type AskInput = { question: { id: string; content: string } } | { interruptId: string; metric: string | null };

export interface AskEvent {
  type: string;
  stepName?: string;
  name?: string;
  value?: unknown;
  message?: string;
  code?: string;
}

/** 发起一次 AG-UI 运行，逐个回调 SSE 事件。 */
export async function streamAsk(
  threadId: string,
  runId: string,
  input: AskInput,
  onEvent: (event: AskEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const body =
    "question" in input
      ? { messages: [{ ...input.question, role: "user" }] }
      : {
          messages: [],
          resume: [
            input.metric === null
              ? { interruptId: input.interruptId, status: "cancelled" }
              : { interruptId: input.interruptId, status: "resolved", payload: { metric: input.metric } },
          ],
        };
  const response = await fetch("/api/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ threadId, runId, ...body }),
    signal,
  });
  if (!response.ok) throw await failure(response);
  if (!response.body) return;

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    let end = buffer.indexOf("\n\n");
    while (end >= 0) {
      const data = buffer
        .slice(0, end)
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim())
        .join("\n");
      buffer = buffer.slice(end + 2);
      if (data) onEvent(JSON.parse(data) as AskEvent);
      end = buffer.indexOf("\n\n");
    }
  }
}
