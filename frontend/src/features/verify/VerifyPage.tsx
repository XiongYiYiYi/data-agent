import { HttpAgent, type RunAgentInput } from "@ag-ui/client";
import {
  AssistantRuntimeProvider,
  AuiIf,
  ComposerPrimitive,
  ExportedMessageRepository,
  MessagePrimitive,
  ThreadPrimitive,
  type DataMessagePartComponent,
  type ThreadHistoryAdapter,
} from "@assistant-ui/react";
import {
  useAgUiInterrupts,
  useAgUiRuntime,
  useAgUiSubmitInterruptResponses,
} from "@assistant-ui/react-ag-ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";

import { fetchIdentities, fetchMe, fetchThread, selectIdentity } from "../../api/client";
import type { IdentityResponse, StoredContentBlock } from "../../api/generated";
import { ContentBlockCard } from "./ContentBlockCard";
import { CONTENT_BLOCK_PART, toThreadMessages } from "./history";

/** 只发送后端接受的字段，避免长会话的历史撑大请求体。 */
class VerifyAgent extends HttpAgent {
  protected override requestInit(input: RunAgentInput): RequestInit {
    const resuming = (input.resume?.length ?? 0) > 0;
    const lastUser = input.messages.findLast((message) => message.role === "user");
    return {
      ...super.requestInit(input),
      body: JSON.stringify({
        threadId: input.threadId,
        runId: input.runId,
        messages: !resuming && lastUser ? [lastUser] : [],
        ...(resuming ? { resume: input.resume } : {}),
      }),
    };
  }
}

function threadStorageKey(identityId: string): string {
  return `data-agent-thread-${identityId}`;
}

function createThreadId(identityId: string): string {
  // crypto.randomUUID 只在安全上下文可用，这里兼容通过 HTTP 访问的场景。
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  const created = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  localStorage.setItem(threadStorageKey(identityId), created);
  return created;
}

function ensureThreadId(identityId: string): string {
  return localStorage.getItem(threadStorageKey(identityId)) ?? createThreadId(identityId);
}

function InterruptPanel() {
  const interrupts = useAgUiInterrupts();
  const submit = useAgUiSubmitInterruptResponses();
  const [metric, setMetric] = useState("GMV");

  if (interrupts.length === 0) {
    return null;
  }

  return (
    <form
      aria-label="确认"
      className="rounded-xl border border-amber-200 bg-amber-50 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        // 失败信息由运行时的 onError 统一展示。
        submit(
          interrupts.map((item) => ({
            interruptId: item.id,
            status: "resolved" as const,
            payload: { metric: metric.trim() },
          })),
        ).catch(() => undefined);
      }}
    >
      <h2 className="text-sm font-semibold text-amber-900">需要确认后才能继续</h2>
      <p className="mt-1 text-sm text-amber-800">
        {interrupts[0]?.message ?? "请确认本次验证使用的指标名称"}
      </p>
      <div className="mt-3 flex gap-2">
        <input
          aria-label="指标名称"
          maxLength={64}
          className="min-w-0 flex-1 rounded-lg border border-amber-300 bg-white px-3 py-2 text-sm"
          value={metric}
          onChange={(event) => setMetric(event.target.value)}
        />
        <button
          type="submit"
          disabled={!metric.trim()}
          className="shrink-0 rounded-lg bg-amber-700 px-3 py-2 text-sm text-white disabled:opacity-40"
        >
          确认并恢复
        </button>
      </div>
    </form>
  );
}

function UserMessage({ id }: { id: string }) {
  return (
    <MessagePrimitive.Root
      data-testid="user-message"
      data-turn-id={id}
      className="flex justify-end"
    >
      <div className="max-w-[80%] rounded-2xl bg-slate-800 px-4 py-2 text-sm break-words text-white">
        <MessagePrimitive.Parts />
      </div>
    </MessagePrimitive.Root>
  );
}

const ContentBlockPart: DataMessagePartComponent = ({ data }) => (
  <ContentBlockCard block={data as StoredContentBlock} />
);
const ASSISTANT_PARTS = { data: { by_name: { [CONTENT_BLOCK_PART]: ContentBlockPart } } };

function AssistantMessage() {
  return (
    <MessagePrimitive.Root
      data-testid="assistant-message"
      className="flex w-full max-w-xl flex-col gap-2 break-words"
    >
      <MessagePrimitive.Parts components={ASSISTANT_PARTS} />
    </MessagePrimitive.Root>
  );
}

function Composer() {
  const waiting = useAgUiInterrupts().length > 0;
  return (
    <ComposerPrimitive.Root className="flex gap-2 rounded-2xl border border-slate-200 bg-white p-2">
      <ComposerPrimitive.Input
        aria-label="验证问题"
        placeholder={waiting ? "请先完成上面的确认" : "输入验证问题"}
        disabled={waiting}
        maxLength={2000}
        className="min-h-10 min-w-0 flex-1 resize-none bg-transparent px-3 py-2 text-sm outline-none"
        rows={1}
      />
      <ComposerPrimitive.Send
        disabled={waiting || undefined}
        className="shrink-0 rounded-xl bg-slate-800 px-4 py-2 text-sm text-white disabled:opacity-40"
      >
        发送
      </ComposerPrimitive.Send>
    </ComposerPrimitive.Root>
  );
}

function VerifyThread({
  identityId,
  threadId,
  onReload,
}: {
  identityId: string;
  threadId: string;
  onReload: () => void;
}) {
  const queryClient = useQueryClient();
  const [failed, setFailed] = useState(false);
  const queryKey = useMemo(() => ["thread", identityId, threadId], [identityId, threadId]);
  const agent = useMemo(() => new VerifyAgent({ url: "/api/agui", threadId }), [threadId]);

  const history = useMemo<ThreadHistoryAdapter>(
    () => ({
      async load() {
        const snapshot = await queryClient.fetchQuery({
          queryKey,
          queryFn: () => fetchThread(threadId),
        });
        return ExportedMessageRepository.fromArray(toThreadMessages(snapshot));
      },
      // 历史由后端在运行时落库。
      async append() {},
    }),
    [queryClient, queryKey, threadId],
  );

  const runtime = useAgUiRuntime({
    agent,
    adapters: { history },
    resumeTranscript: "appended",
    joinStrategy: "concat-content",
    onError: () => setFailed(true),
  });

  // 运行结束或中断后刷新侧栏，此时后端已经落库。
  useEffect(() => {
    const subscription = agent.subscribe({
      onRunFinalized: () => {
        void queryClient.invalidateQueries({ queryKey });
      },
    });
    return () => subscription.unsubscribe();
  }, [agent, queryClient, queryKey]);

  const threadQuery = useQuery({
    queryKey,
    queryFn: () => fetchThread(threadId),
    refetchOnWindowFocus: false,
  });
  const blocks = threadQuery.data?.contentBlocks ?? [];

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <section
          aria-label="对话区"
          className="flex h-[70vh] min-h-96 flex-col rounded-2xl border border-slate-200 bg-slate-50"
        >
          <ThreadPrimitive.Root className="flex h-full min-h-0 flex-col">
            <ThreadPrimitive.Viewport className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
              <AuiIf condition={(state) => state.thread.isEmpty}>
                <p className="text-sm text-slate-500">
                  发送一条消息，系统会给出假数据依据，并在确认指标后恢复运行。
                </p>
              </AuiIf>
              <ThreadPrimitive.Messages>
                {({ message }) =>
                  message.role === "user" ? <UserMessage id={message.id} /> : <AssistantMessage />
                }
              </ThreadPrimitive.Messages>
              <InterruptPanel />
              {failed && (
                <div role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-800">
                  运行没有完成。
                  <button type="button" className="ml-2 underline" onClick={onReload}>
                    重新载入会话
                  </button>
                </div>
              )}
            </ThreadPrimitive.Viewport>
            <div className="p-3">
              <Composer />
            </div>
          </ThreadPrimitive.Root>
        </section>
        <aside aria-label="已存库的内容块" className="space-y-3">
          <h2 className="text-sm font-semibold text-slate-800">已存库的内容块</h2>
          <p className="text-xs text-slate-500">每次运行结束或中断后从接口刷新。</p>
          {blocks.length === 0 && <p className="text-sm text-slate-400">暂无内容块</p>}
          {blocks.map((block) => (
            <ContentBlockCard key={block.id} block={block} />
          ))}
        </aside>
      </div>
    </AssistantRuntimeProvider>
  );
}

function Workspace({ identity }: { identity: IdentityResponse }) {
  const [threadId, setThreadId] = useState(() => ensureThreadId(identity.id));
  const [generation, setGeneration] = useState(0);

  return (
    <div className="space-y-3">
      <button
        type="button"
        className="inline-flex items-center gap-1 rounded-lg bg-white px-3 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200"
        onClick={() => setThreadId(createThreadId(identity.id))}
      >
        <Plus className="size-4" aria-hidden />
        新会话
      </button>
      <VerifyThread
        key={`${threadId}-${generation}`}
        identityId={identity.id}
        threadId={threadId}
        onReload={() => setGeneration((value) => value + 1)}
      />
    </div>
  );
}

export function VerifyPage() {
  const queryClient = useQueryClient();
  const identitiesQuery = useQuery({ queryKey: ["identities"], queryFn: fetchIdentities });
  const meQuery = useQuery({ queryKey: ["me"], queryFn: fetchMe, retry: false });
  const [switching, setSwitching] = useState(false);
  const activeIdentity = switching ? null : (meQuery.data ?? null);

  async function onSelect(identityId: string) {
    // 先卸载旧会话，避免用新身份请求旧会话。
    setSwitching(true);
    try {
      queryClient.setQueryData(["me"], await selectIdentity(identityId));
    } finally {
      setSwitching(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-6xl flex-col gap-5 px-4 py-6">
      <header className="space-y-2">
        <p className="text-xs tracking-[0.2em] text-slate-500">第 1 步骨架</p>
        <h1 className="text-2xl font-semibold text-slate-900">协议验证页</h1>
        <p className="max-w-3xl text-sm leading-6 text-slate-600">
          使用假数据走通 LangGraph、AG-UI 和 assistant-ui。身份只从服务端登录会话读取，编辑和重新生成已关闭。
        </p>
      </header>
      <section className="flex flex-wrap items-center gap-2">
        {(identitiesQuery.data ?? []).map((item) => (
          <button
            key={item.id}
            type="button"
            className={`rounded-full px-3 py-1.5 text-sm ${
              activeIdentity?.id === item.id
                ? "bg-slate-800 text-white"
                : "bg-white text-slate-700 ring-1 ring-slate-200"
            }`}
            onClick={() => void onSelect(item.id)}
          >
            {item.displayName}
          </button>
        ))}
        <span className="text-sm text-slate-500">
          当前身份：{activeIdentity?.displayName ?? "未选择"}
        </span>
        <Link to="/login" className="text-sm text-blue-700 underline">
          登录页
        </Link>
      </section>
      {activeIdentity ? (
        <Workspace key={activeIdentity.id} identity={activeIdentity} />
      ) : (
        <p className="text-sm text-slate-500">请先选择一个测试身份。</p>
      )}
    </main>
  );
}
