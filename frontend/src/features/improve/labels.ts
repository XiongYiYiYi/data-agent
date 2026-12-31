import type { ChangeDraft, FailureCase, Release } from "../../api/generated";

export const ROOT = "/improve";

export const SOURCE: Record<FailureCase["source"], string> = {
  down: "点踩",
  rejected: "拒答",
  invalid: "校验失败",
  failed: "执行出错",
};

export const CASE_STATUS: Record<FailureCase["status"], string> = {
  pending: "待标注",
  drafting: "起草中",
  backlog: "待开发",
  fixed: "已修复",
  manual: "转人工",
  closed: "已关闭",
};

export const CAUSES: {
  cause: NonNullable<FailureCase["cause"]>;
  name: string;
  kind?: ChangeDraft["kind"];
  next: string;
  hint: string;
}[] = [
  { cause: "missing_synonym", name: "缺同义词", kind: "synonym", next: "起草变更", hint: "指标或维度存在，但系统不认识这个叫法" },
  { cause: "missing_template", name: "缺查询模板", kind: "template", next: "起草变更", hint: "现有指标和维度能组合出来，但缺少对应的问法" },
  { cause: "needs_code", name: "需要改代码", next: "记录待开发", hint: "缺少指标、数据或功能，配置解决不了" },
  { cause: "out_of_scope", name: "超出支持范围", next: "关闭", hint: "不属于经营数据分析，拒答是对的" },
  { cause: "not_issue", name: "不是问题", next: "关闭", hint: "回答正确，或是偶发故障" },
];

export const causeName = (cause: FailureCase["cause"]) => CAUSES.find((c) => c.cause === cause)?.name;

export const DRAFT_STATUS: Record<ChangeDraft["status"], string> = {
  invalid: "校验未通过",
  pending: "待审批",
  rejected: "已驳回",
  approved: "回归中",
  failed: "回归未通过",
  merged: "已发布",
  reverted: "已回滚",
};

export const KIND: Record<ChangeDraft["kind"], string> = { synonym: "新增同义词", template: "新增查询模板" };

export const RELEASE_STATUS: Record<Release["status"], string> = {
  running: "回归中",
  merged: "已合并",
  failed: "已关闭",
  error: "出错",
  reverted: "已回滚",
};

export const STAGE: Record<string, string> = {
  opening: "创建 PR",
  gating: "运行回归",
  merging: "合并发布",
  done: "完成",
};

const TONE: Record<string, string> = {
  点踩: "bg-rose-50 text-rose-700 ring-rose-200",
  拒答: "bg-amber-50 text-amber-800 ring-amber-200",
  校验失败: "bg-orange-50 text-orange-800 ring-orange-200",
  执行出错: "bg-rose-50 text-rose-700 ring-rose-200",
  待标注: "bg-amber-50 text-amber-800 ring-amber-200",
  起草中: "bg-sky-50 text-sky-700 ring-sky-200",
  待开发: "bg-violet-50 text-violet-700 ring-violet-200",
  已修复: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  转人工: "bg-rose-50 text-rose-700 ring-rose-200",
  已关闭: "bg-zinc-100 text-zinc-600 ring-zinc-200",
  校验未通过: "bg-rose-50 text-rose-700 ring-rose-200",
  待审批: "bg-amber-50 text-amber-800 ring-amber-200",
  已驳回: "bg-zinc-100 text-zinc-600 ring-zinc-200",
  回归中: "bg-sky-50 text-sky-700 ring-sky-200",
  回归未通过: "bg-rose-50 text-rose-700 ring-rose-200",
  已发布: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  已回滚: "bg-zinc-100 text-zinc-600 ring-zinc-200",
  已合并: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  出错: "bg-rose-50 text-rose-700 ring-rose-200",
};

export const tone = (name: string) => TONE[name] ?? "bg-zinc-100 text-zinc-600 ring-zinc-200";

export const button =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm whitespace-nowrap hover:bg-zinc-50 disabled:opacity-40";
export const primary =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-zinc-900 px-3 py-1.5 text-sm whitespace-nowrap text-white hover:bg-zinc-700 disabled:opacity-40";
export const field = "max-w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";
export const link = "text-blue-700 hover:underline";

export const when = (iso: string) =>
  new Date(iso).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });

export const short = (id: string) => id.slice(0, 8);

export const PERIOD: Record<string, string> = {
  yesterday: "昨天",
  last_7_days: "近 7 天",
  last_30_days: "近 30 天",
  this_week: "本周",
  last_week: "上周",
  this_month: "本月",
  last_month: "上月",
};
