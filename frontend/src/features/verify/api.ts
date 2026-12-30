import type { Identity, ThreadSnapshot } from "./types";

async function parseJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new Error(`请求失败：${response.status}`);
  }
  return (await response.json()) as T;
}

export async function fetchIdentities(): Promise<Identity[]> {
  const data = await parseJson<{ items: Identity[] }>(
    await fetch("/api/identities", { credentials: "include" }),
  );
  return data.items;
}

export async function selectIdentity(identityId: string): Promise<Identity> {
  return parseJson<Identity>(
    await fetch("/api/test-identity", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ identity_id: identityId }),
    }),
  );
}

export async function fetchMe(): Promise<Identity | null> {
  const response = await fetch("/api/me", { credentials: "include" });
  if (response.status === 401) {
    return null;
  }
  return parseJson<Identity>(response);
}

export async function fetchThread(threadId: string): Promise<ThreadSnapshot> {
  return parseJson<ThreadSnapshot>(
    await fetch(`/api/threads/${threadId}`, { credentials: "include" }),
  );
}
