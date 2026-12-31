import { createContext, useContext } from "react";

import type { Account } from "../catalog";
import type { Op, Status, World } from "./model";
import type { Verdict } from "./rules";

export interface Store { world: World; account: Account; run: (op: Op) => void }
export const StoreContext = createContext<Store | null>(null);
export const useStore = () => useContext(StoreContext)!;

export const button = "inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm whitespace-nowrap hover:bg-zinc-50 disabled:opacity-40";
export const primary = "inline-flex items-center justify-center gap-1.5 rounded-lg bg-zinc-900 px-3 py-1.5 text-sm whitespace-nowrap text-white hover:bg-zinc-700 disabled:opacity-40";
export const field = "max-w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";
export const link = "text-blue-700 hover:underline";

export const STATUS_STYLE: Record<Status, string> = {
  待确认: "bg-amber-50 text-amber-800 ring-amber-200",
  执行中: "bg-sky-50 text-sky-800 ring-sky-200",
  待验证: "bg-indigo-50 text-indigo-800 ring-indigo-200",
  已出结果: "bg-zinc-50 text-zinc-800 ring-zinc-300",
  已存档: "bg-zinc-100 text-zinc-600 ring-zinc-200",
  已驳回: "bg-zinc-100 text-zinc-500 ring-zinc-200",
};
export const VERDICT_STYLE: Record<Verdict, string> = {
  有效: "bg-emerald-600 text-white",
  无效: "bg-rose-600 text-white",
  无法判断: "bg-zinc-500 text-white",
};
