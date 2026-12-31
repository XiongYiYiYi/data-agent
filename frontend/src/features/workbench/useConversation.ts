import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";

import type { ThreadActivity, ThreadSnapshot } from "../../api/generated";
import { ApiError, fetchActivity, fetchConversation, saveFeedback, stopRun, streamAsk, type AskInput } from "../../api/workbench";
import { newId, toTurns, type Basis, type LiveRun, type Rating } from "./model";

const POLL_MS = 1000;

interface State {
  snapshot: ThreadSnapshot;
  activity: ThreadActivity;
}

interface Problem {
  threadId: string;
  text: string;
  /** 读取失败引起的提示，之后读取成功就消失。 */
  since?: number;
}

const refused = (error: unknown) => error instanceof ApiError && error.status < 500;
const message = (error: unknown, fallback: string) => (error instanceof ApiError ? error.message : fallback);

/**
 * 会话内容一律以服务端为准。事件流只用来显示进度，
 * 无论成功还是失败，结束后都重新读取服务端状态。
 */
export function useConversation(userId: string, threadId: string | null) {
  const client = useQueryClient();
  const [lives, setLives] = useState<Record<string, LiveRun>>({});
  const [problem, setProblem] = useState<Problem | null>(null);
  const [stopping, setStopping] = useState<string | null>(null);
  const active = useRef(new Map<string, { accepted: boolean; stopWanted: boolean }>());
  const streams = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    streams.current = controller;
    return () => controller.abort();
  }, []);

  const keyOf = (id: string | null) => ["workbench", userId, "thread", id];
  const load = async (id: string): Promise<State> => {
    // 先读会话，读取时可能补写上次没落库的结果。
    const snapshot = await fetchConversation(id);
    return { snapshot, activity: await fetchActivity(id) };
  };
  const refreshList = () => client.invalidateQueries({ queryKey: ["workbench", userId, "threads"] });
  const refresh = async (id: string) => {
    await client.cancelQueries({ queryKey: keyOf(id) });
    return client.fetchQuery({ queryKey: keyOf(id), queryFn: () => load(id), staleTime: 0, retry: 1 });
  };

  const here = (threadId && lives[threadId]) || null;
  const query = useQuery({
    queryKey: keyOf(threadId),
    queryFn: () => load(threadId!),
    enabled: Boolean(threadId) && !here,
    retry: (count, error) => !refused(error) && count < 2,
    // 刷新页面或连接中断后，轮询到运行结束；读取失败时持续重试到恢复。
    refetchInterval: ({ state }) => {
      if (state.error && !refused(state.error)) return POLL_MS * 2;
      return state.data?.snapshot.running ? POLL_MS : false;
    },
  });
  const data = threadId ? query.data : undefined;
  const turns = useMemo(() => toTurns(data?.snapshot, data?.activity.items ?? [], here), [data, here]);

  const report = (id: string, text: string, since?: number) => {
    setProblem({ threadId: id, text, since });
  };
  const check = (error: unknown) => {
    if (error instanceof ApiError && error.status === 401) void client.invalidateQueries({ queryKey: ["me"] });
  };

  async function sendStop(id: string) {
    setStopping(id);
    try {
      const { stopped } = await stopRun(id);
      if (!active.current.has(id)) {
        const { snapshot } = await refresh(id);
        if (!stopped && snapshot.running) report(id, "暂时无法停止这次分析，请稍后重试。");
      }
    } catch (error) {
      check(error);
      report(id, message(error, "停止没有成功，请重试。"));
    } finally {
      setStopping(null);
    }
  }

  function stop() {
    if (!threadId) return;
    const run = active.current.get(threadId);
    if (run && !run.accepted) {
      // 服务端还没接下这次运行，等开始后再停。
      run.stopWanted = true;
      setStopping(threadId);
      return;
    }
    void sendStop(threadId);
  }

  /** 返回 false 表示确定服务端没有接受这次请求。 */
  async function run(id: string, turnId: string, question: string, input: AskInput): Promise<boolean> {
    if (active.current.has(id)) return false;
    const current = { accepted: false, stopWanted: false };
    active.current.set(id, current);
    const runId = newId();
    setProblem(null);
    setLives((all) => ({ ...all, [id]: { turnId, question, steps: [] } }));

    let failure: unknown = null;
    let ended = false;
    try {
      await streamAsk(
        id,
        runId,
        input,
        (event) => {
          if (!current.accepted) {
            current.accepted = true;
            void refreshList();
            if (current.stopWanted) void sendStop(id);
          }
          const step = event.stepName;
          if (event.type === "STEP_STARTED" && step) {
            setLives((all) => (all[id] ? { ...all, [id]: { ...all[id], steps: [...all[id].steps, step] } } : all));
          }
          if (event.type === "CUSTOM" && event.name === "attribution_basis") {
            const preview = (event.value as { extra?: Basis } | undefined)?.extra;
            setLives((all) => (all[id] ? { ...all, [id]: { ...all[id], preview } } : all));
          }
          if (event.type === "RUN_FINISHED" || event.type === "RUN_ERROR") ended = true;
          if (event.type === "RUN_ERROR") failure = new Error(event.message);
        },
        streams.current?.signal ?? new AbortController().signal,
      );
    } catch (error) {
      failure = error;
      check(error);
    }

    let accepted = current.accepted;
    if (!streams.current?.signal.aborted) {
      try {
        const { snapshot } = await refresh(id);
        const recorded = snapshot.lastRun?.clientRunId === runId;
        accepted = accepted || recorded || ("question" in input && snapshot.messages.some((m) => m.id === turnId));
        // 已登记的失败由卡片按服务端状态展示，这里只提示没有登记的错误。
        if (!recorded && (failure || !ended)) {
          report(id, message(failure, "连接中断，请稍后重试。"));
        } else if (recorded && failure instanceof Error && snapshot.lastRun?.status !== "failed" && ended) {
          report(id, failure.message || "运行没有完成，请稍后重试。");
        }
      } catch (error) {
        check(error);
        // 是否受理未知时不把问题放回输入框，避免重复提问。
        accepted = accepted || !refused(failure);
        report(id, message(error, "连接中断，正在重新连接…"), Date.now());
      }
      void refreshList();
    }
    active.current.delete(id);
    setLives((all) => Object.fromEntries(Object.entries(all).filter(([key]) => key !== id)));
    if (current.stopWanted && !current.accepted) setStopping(null);
    return accepted;
  }

  const rate = useMutation({
    mutationFn: ({ runId, rating }: { id: string; runId: string; rating: Rating | null }) => saveFeedback(runId, rating),
    onSuccess: (saved, { id }) => {
      setProblem(null);
      client.setQueryData<State>(keyOf(id), (old) =>
        old && {
          ...old,
          activity: { items: old.activity.items.map((r) => (r.runId === saved.runId ? { ...r, rating: saved.rating } : r)) },
        },
      );
    },
    onError: (error, { id }) => {
      check(error);
      report(id, message(error, "反馈没有保存，请重试。"));
    },
  });

  return {
    turns,
    loading: Boolean(threadId) && !here && query.isPending,
    loadError: query.isError && !data ? message(query.error, "无法读取会话，请稍后重试。") : null,
    reload: () => void query.refetch(),
    running: Boolean(here) || Boolean(data?.snapshot.running),
    waiting: !here && Boolean(data?.snapshot.interrupt),
    stopping: stopping !== null && stopping === threadId,
    problem: problem && problem.threadId === threadId && !(problem.since && query.dataUpdatedAt > problem.since) ? problem.text : null,
    dismiss: () => setProblem(null),
    ask: (id: string, question: string) => {
      const turnId = newId();
      return run(id, turnId, question, { question: { id: turnId, content: question } });
    },
    resolve: (turnId: string, question: string, interruptId: string, metric: string | null) =>
{
      if (threadId) void run(threadId, turnId, question, { interruptId, metric });
    },
    stop,
    rate: (runId: string, rating: Rating | null) => {
      if (threadId) rate.mutate({ id: threadId, runId, rating });
    },
  };
}
