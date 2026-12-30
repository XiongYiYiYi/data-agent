import type {
  IdentityBody,
  IdentityListResponse,
  IdentityResponse,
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
    await fetch("/api/test-identity", {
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
