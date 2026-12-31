import type {
  ChangeDraft,
  ChangeDraftList,
  FailureCase,
  FailureCaseList,
  LabelBody,
  Release,
  ReleaseList,
} from "./generated";

/** 带状态码的接口错误，message 可直接展示。 */
export class ImproveError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T | null> {
  const response = await fetch(path, init);
  if (response.status === 401) return null;
  if (!response.ok) {
    let detail = `请求失败（${response.status}），请稍后重试。`;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // 代理返回的错误页不是 JSON，沿用默认提示。
    }
    throw new ImproveError(response.status, detail);
  }
  return (await response.json()) as T;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const listCases = (status = "", source = "") => {
  const q = new URLSearchParams();
  if (status) q.set("status", status);
  if (source) q.set("source", source);
  const suffix = q.size ? `?${q}` : "";
  return call<FailureCaseList>(`/api/improve/cases${suffix}`);
};

export const getCase = (id: string) => call<FailureCase>(`/api/improve/cases/${encodeURIComponent(id)}`);

export const labelCase = (id: string, body: LabelBody) =>
  call<FailureCase>(`/api/improve/cases/${encodeURIComponent(id)}/label`, json(body));

export const unlabelCase = (id: string) =>
  call<FailureCase>(`/api/improve/cases/${encodeURIComponent(id)}/unlabel`, { method: "POST" });

export const redraftCase = (id: string) =>
  call<ChangeDraft>(`/api/improve/cases/${encodeURIComponent(id)}/drafts`, { method: "POST" });

export const listDrafts = (caseId = "") =>
  call<ChangeDraftList>(`/api/improve/drafts${caseId ? `?case_id=${encodeURIComponent(caseId)}` : ""}`);

export const getDraft = (id: string) => call<ChangeDraft>(`/api/improve/drafts/${encodeURIComponent(id)}`);

export const rewriteQuestion = (id: string, question: string) =>
  call<ChangeDraft>(`/api/improve/drafts/${encodeURIComponent(id)}/question`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });

export const retrialDraft = (id: string) =>
  call<ChangeDraft>(`/api/improve/drafts/${encodeURIComponent(id)}/retrial`, { method: "POST" });

export const approveDraft = (id: string) =>
  call<ChangeDraft>(`/api/improve/drafts/${encodeURIComponent(id)}/approve`, { method: "POST" });

export const rejectDraft = (id: string, note: string) =>
  call<ChangeDraft>(`/api/improve/drafts/${encodeURIComponent(id)}/reject`, json({ note: note || null }));

export const listReleases = () => call<ReleaseList>("/api/improve/releases");

export const getRelease = (id: string) => call<Release>(`/api/improve/releases/${encodeURIComponent(id)}`);

export const revertRelease = (id: string) =>
  call<Release>(`/api/improve/releases/${encodeURIComponent(id)}/revert`, { method: "POST" });
