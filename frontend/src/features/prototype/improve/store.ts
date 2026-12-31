import { createContext, useContext } from "react";

import type { DraftStatus, Op, PrStatus, Status, World } from "./model";
import type { Source } from "./rules";

export const StoreContext = createContext<{ world: World; run: (op: Op) => void } | null>(null);
export const useStore = () => useContext(StoreContext)!;

const amber = "bg-amber-50 text-amber-800 ring-amber-200";
const blue = "bg-sky-50 text-sky-800 ring-sky-200";
const green = "bg-emerald-50 text-emerald-800 ring-emerald-200";
const red = "bg-rose-50 text-rose-800 ring-rose-200";
const gray = "bg-zinc-100 text-zinc-600 ring-zinc-200";
const violet = "bg-violet-50 text-violet-800 ring-violet-200";

export const TONE: Record<Status | DraftStatus | PrStatus | Source | "已回滚" | "生效中", string> = {
  待标注: amber, 待审批: amber, 起草中: blue, 回归中: blue, 待开发: violet,
  已修复: green, 已发布: green, 已合并: green, 生效中: green,
  转人工: red, 校验未通过: red, 回归未通过: red, 已关闭: gray, 已驳回: gray, 已回滚: gray,
  点踩: "bg-white text-zinc-700 ring-zinc-300", 拒答: "bg-white text-zinc-700 ring-zinc-300",
  校验失败: "bg-white text-zinc-700 ring-zinc-300", 执行出错: "bg-white text-zinc-700 ring-zinc-300",
};
