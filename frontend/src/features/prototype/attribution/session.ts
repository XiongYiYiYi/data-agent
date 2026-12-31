import type { Account } from "../catalog";
import { analyze, presets, type Analysis } from "./data";

export type Turn =
  | { id: number; question: string; kind: "running"; a: Analysis; done: number }
  | { id: number; question: string; kind: "done"; a: Analysis }
  | { id: number; question: string; kind: "rejected" | "forbidden"; text: string };

export interface Session { id: number; title: string; turns: Turn[] }
export interface ChatState { active: number | null; sessions: Session[] }

export function initialChat(account: Account): ChatState {
  const sessions = presets(account).map((q, i) => {
    const a = analyze(q, account);
    return { id: i, title: a.question, turns: [{ id: i, question: a.question, kind: "done" as const, a }] };
  });
  return { active: 0, sessions };
}

export const ROOT = "/prototype/attribution";
