import { HttpAgent, type RunAgentInput } from "@ag-ui/client";
import {
  AssistantRuntimeProvider,
  AuiIf,
  ComposerPrimitive,
  ExportedMessageRepository,
  MessagePrimitive,
  ThreadPrimitive,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import {
  useAgUiInterrupts,
  useAgUiRuntime,
  useAgUiSubmitInterruptResponses,
} from "@assistant-ui/react-ag-ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { fetchIdentities, fetchMe, fetchThread, selectIdentity } from "./api";
import { ContentBlockCard } from "./ContentBlockCard";
import type { ContentBlock, Identity } from "./types";

class CookieHttpAgent extends HttpAgent {
  protected override requestInit(input: RunAgentInput): RequestInit {
    return {
      ...super.requestInit(input),
      credentials: "include",
    };
  }
}

function threadStorageKey(identityId: string): string {
  return `data-agent-thread-${identityId}`;
}

function ensureThreadId(identityId: string): string {
  const key = threadStorageKey(identityId);
  const existing = localStorage.getItem(key);
  if (existing) {
    return existing;
  }
  const created = crypto.randomUUID();
  localStorage.setItem(key, created);
  return created;
}

function InterruptPanel() {
  const interrupts = useAgUiInterrupts();
  const submit = useAgUiSubmitInterruptResponses();
  const [metric, setMetric] = useState("GMV");

  if (interrupts.length === 0) {
    return null;
  }

  return (
    <section className="rounded-xl border border-amber-200 bg-amber-50 p-4">
      <h2 className="text-sm font-semibold text-amber-900">需要确认后才能继续</h2>
      <p className="mt-1 text-sm text-amber-800">
        {interrupts[0]?.message ?? "请确认本次验证使用的指标名称"}
      </p>
      <div className="mt-3 flex gap-2">
        <input
          aria-label="指标名称"
          className="flex-1 rounded-lg border border-amber-300 px-3 py-2 text-sm"
          value={metric}
          onChange={(event) => setMetric(event.target.value)}
        />
        <button
          type="button"
          className="rounded-lg bg-amber-700 px-3 py-2 text-sm text-white"
          onClick={() =>
            void submit(
              interrupts.map((item) => ({
                interruptId: item.id,
                status: "resolved" as const,
                payload: { metric },
              })),
            )
          }
        >
          确认并恢复
        </button>
      </div>
    </section>
  );
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="flex justify-end">
      <div className="max-w-[80%] rounded-2xl bg-slate-800 px-4 py-2 text-sm text-white">
        <MessagePrimitive.Parts />
      </div>
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="flex justify-start">
      <div className="max-w-[80%] space-y-2 rounded-2xl bg-white px-4 py-2 text-sm shadow-sm">
        <MessagePrimitive.Parts
          components={{
            data: {
              by_name: {
                content_block: ({ data }) => (
                  <ContentBlockCard block={data as ContentBlock} />
                ),
              },
            },
          }}
        />
      </div>
    </MessagePrimitive.Root>
  );
}

function VerifyThread({ identity }: { identity: Identity }) {
  const queryClient = useQueryClient();
  const threadId = useMemo(() => ensureThreadId(identity.id), [identity.id]);
  const agent = useMemo(
    () =>
      new CookieHttpAgent({
        url: "/api/agui",
        threadId,
      }),
    [threadId],
  );

  const runtime = useAgUiRuntime({
    agent,
    adapters: {
      history: {
        async load() {
          try {
            const snapshot = await fetchThread(threadId);
            const messages: ThreadMessageLike[] = snapshot.messages.map((item) => ({
              id: item.id,
              role: item.role === "user" ? "user" : "assistant",
              content: [{ type: "text" as const, text: item.content }],
            }));
            if (snapshot.contentBlocks.length > 0) {
              const dataParts = snapshot.contentBlocks.map((block) => ({
                type: "data-content_block" as const,
                data: block,
              }));
              const last = messages.at(-1);
              if (last && last.role === "assistant" && Array.isArray(last.content)) {
                messages[messages.length - 1] = {
                  ...last,
                  content: [...last.content, ...dataParts],
                };
              } else {
                messages.push({
                  id: `blocks-${threadId}`,
                  role: "assistant",
                  content: dataParts,
                });
              }
            }
            return ExportedMessageRepository.fromArray(messages);
          } catch {
            return ExportedMessageRepository.fromArray([]);
          }
        },
        async append() {
          return;
        },
      },
    },
  });

  const blocksQuery = useQuery({
    queryKey: ["thread-blocks", identity.id, threadId],
    queryFn: async () => {
      try {
        return await fetchThread(threadId);
      } catch {
        return {
          threadId,
          messages: [],
          contentBlocks: [],
          interrupt: null,
        };
      }
    },
  });

  useEffect(() => {
    const timer = window.setInterval(() => {
      void queryClient.invalidateQueries({
        queryKey: ["thread-blocks", identity.id, threadId],
      });
    }, 1500);
    return () => window.clearInterval(timer);
  }, [identity.id, queryClient, threadId]);

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <section className="flex h-[70vh] flex-col rounded-2xl border border-slate-200 bg-slate-50">
          <ThreadPrimitive.Root className="flex h-full flex-col">
            <ThreadPrimitive.Viewport className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
              <AuiIf condition={(state) => state.thread.isEmpty}>
                <p className="text-sm text-slate-500">
                  发送一条消息，系统会给出假数据依据，并在确认指标后恢复运行。
                </p>
              </AuiIf>
              <ThreadPrimitive.Messages>
                {({ message }) =>
                  message.role === "user" ? <UserMessage /> : <AssistantMessage />
                }
              </ThreadPrimitive.Messages>
              <InterruptPanel />
              <ThreadPrimitive.ViewportFooter className="sticky bottom-0 bg-slate-50 pt-2">
                <ComposerPrimitive.Root className="flex gap-2 rounded-2xl border border-slate-200 bg-white p-2">
                  <ComposerPrimitive.Input
                    placeholder="输入验证问题，拼写中按回车不会发送"
                    className="min-h-10 flex-1 resize-none bg-transparent px-3 py-2 text-sm outline-none"
                    rows={1}
                  />
                  <ComposerPrimitive.Send className="rounded-xl bg-slate-800 px-4 py-2 text-sm text-white disabled:opacity-40">
                    发送
                  </ComposerPrimitive.Send>
                </ComposerPrimitive.Root>
              </ThreadPrimitive.ViewportFooter>
            </ThreadPrimitive.Viewport>
          </ThreadPrimitive.Root>
        </section>
        <aside className="space-y-3">
          <h2 className="text-sm font-semibold text-slate-800">已存库的内容块</h2>
          <p className="text-xs text-slate-500">刷新页面后仍从接口读取，不依赖检查点回放。</p>
          {(blocksQuery.data?.contentBlocks ?? []).map((block) => (
            <ContentBlockCard key={block.id} block={block} />
          ))}
        </aside>
      </div>
    </AssistantRuntimeProvider>
  );
}

export function VerifyPage() {
  const queryClient = useQueryClient();
  const identitiesQuery = useQuery({
    queryKey: ["identities"],
    queryFn: fetchIdentities,
  });
  const meQuery = useQuery({
    queryKey: ["me"],
    queryFn: fetchMe,
    retry: false,
  });
  const [selectedIdentity, setSelectedIdentity] = useState<Identity | null | undefined>(
    undefined,
  );
  const activeIdentity =
    selectedIdentity === undefined ? (meQuery.data ?? null) : selectedIdentity;

  async function onSelect(identityId: string) {
    setSelectedIdentity(null);
    const identity = await selectIdentity(identityId);
    setSelectedIdentity(identity);
    await queryClient.invalidateQueries({ queryKey: ["me"] });
    await queryClient.invalidateQueries({ queryKey: ["thread-blocks"] });
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-6xl flex-col gap-6 px-4 py-8">
      <header className="space-y-2">
        <p className="text-xs tracking-[0.2em] text-slate-500">第 1 步骨架</p>
        <h1 className="text-2xl font-semibold text-slate-900">协议验证页</h1>
        <p className="max-w-3xl text-sm leading-6 text-slate-600">
          使用假数据走通 LangGraph、AG-UI 和 assistant-ui。身份只从服务端测试身份读取，编辑和重新生成已关闭。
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
      </section>
      {activeIdentity ? (
        <VerifyThread identity={activeIdentity} />
      ) : (
        <p className="text-sm text-slate-500">请先选择一个测试身份。</p>
      )}
    </main>
  );
}
