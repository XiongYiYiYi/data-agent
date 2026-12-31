import type {
  AdminLoginBody,
  Dictionary,
  EffectCases,
  EvalCases,
  EvalOverview,
  IdentityBody,
  IdentityListResponse,
  IdentityResponse,
  ImproveCases,
  ThreadSnapshot,
} from "./generated";

async function parseJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new Error(`请求失败：${response.status}`);
  }
  return (await response.json()) as T;
}

export async function fetchIdentities(): Promise<IdentityResponse[]> {
  const data = await parseJson<IdentityListResponse>(await fetch("/api/identities"));
  return data.items;
}

export async function selectIdentity(identityId: string): Promise<IdentityResponse> {
  const body: IdentityBody = { identity_id: identityId };
  return parseJson<IdentityResponse>(
    await fetch("/api/auth/demo", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

export async function fetchMe(): Promise<IdentityResponse | null> {
  const response = await fetch("/api/me");
  if (response.status === 401) {
    return null;
  }
  return parseJson<IdentityResponse>(response);
}

export async function fetchThread(threadId: string): Promise<ThreadSnapshot> {
  return parseJson<ThreadSnapshot>(
    await fetch(`/api/threads/${encodeURIComponent(threadId)}`),
  );
}

export class LoginError extends Error {}

export async function loginAdmin(password: string): Promise<IdentityResponse> {
  const body: AdminLoginBody = { password };
  const response = await fetch("/api/auth/admin", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (response.status === 401 || response.status === 429) {
    const data = (await response.json()) as { detail: string };
    throw new LoginError(data.detail);
  }
  return parseJson<IdentityResponse>(response);
}

export async function logout(): Promise<void> {
  const response = await fetch("/api/auth/logout", { method: "POST" });
  if (!response.ok) {
    throw new Error(`请求失败：${response.status}`);
  }
}

/** 读取指标字典。登录失效时返回 null。 */
export async function fetchDictionary(): Promise<Dictionary | null> {
  const response = await fetch("/api/metrics");
  if (response.status === 401) return null;
  return parseJson<Dictionary>(response);
}

/** 读取评测汇总。登录失效时返回 null。 */
export async function fetchEvals(): Promise<EvalOverview | null> {
  const response = await fetch("/api/evaluations");
  if (response.status === 401) return null;
  return parseJson<EvalOverview>(response);
}

/** 读取逐题明细，仅管理员可用。登录失效时返回 null。 */
export async function fetchEvalCases(runId: string): Promise<EvalCases | null> {
  const response = await fetch(`/api/evaluations/${encodeURIComponent(runId)}/cases`);
  if (response.status === 401) return null;
  return parseJson<EvalCases>(response);
}

/** 读取效果验证评测的逐个任务明细，仅管理员可用。登录失效时返回 null。 */
export async function fetchEffectCases(runId: string): Promise<EffectCases | null> {
  const response = await fetch(`/api/evaluations/${encodeURIComponent(runId)}/effects`);
  if (response.status === 401) return null;
  return parseJson<EffectCases>(response);
}

/** 读取质量闭环评测的逐例明细，仅管理员可用。登录失效时返回 null。 */
export async function fetchImproveCases(runId: string): Promise<ImproveCases | null> {
  const response = await fetch(`/api/evaluations/${encodeURIComponent(runId)}/improve`);
  if (response.status === 401) return null;
  return parseJson<ImproveCases>(response);
}
