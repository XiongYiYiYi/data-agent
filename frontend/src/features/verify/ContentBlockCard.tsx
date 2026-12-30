import type { ContentBlock } from "./types";

const KIND_LABEL: Record<ContentBlock["kind"], string> = {
  conclusion: "结论",
  evidence: "依据",
  clarification: "澄清",
  step: "步骤",
};

export function ContentBlockCard({ block }: { block: ContentBlock }) {
  return (
    <article
      data-testid={`content-block-${block.kind}`}
      className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm"
    >
      <p className="text-xs tracking-wide text-slate-500">{KIND_LABEL[block.kind]}</p>
      <h3 className="mt-1 text-sm font-semibold text-slate-800">{block.title}</h3>
      <p className="mt-1 text-sm leading-6 text-slate-700">{block.body}</p>
    </article>
  );
}
