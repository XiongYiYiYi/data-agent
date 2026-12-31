import type { DemoCase, DemoCaseList, DemoStatus } from "./generated";

async function readJson<T>(path: string): Promise<T> {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`请求失败：${response.status}`);
  return (await response.json()) as T;
}

export const fetchDemoCases = () => readJson<DemoCaseList>("/api/demo/cases");

export const fetchDemoCase = (id: string) =>
  readJson<DemoCase>(`/api/demo/cases/${encodeURIComponent(id)}`);

export const fetchDemoStatus = () => readJson<DemoStatus>("/api/demo/status");
