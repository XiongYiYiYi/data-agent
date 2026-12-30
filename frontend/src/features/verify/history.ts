import type { ThreadMessageLike } from "@assistant-ui/react";
import { fromAgUiMessages, type AgUiInterrupt } from "@assistant-ui/react-ag-ui";

import type { PendingInterrupt, StoredContentBlock, ThreadSnapshot } from "../../api/generated";

export const CONTENT_BLOCK_PART = "content_block";

function toAgUiInterrupt(item: PendingInterrupt): AgUiInterrupt {
  return {
    id: item.id,
    reason: item.reason,
    ...(item.message !== null ? { message: item.message } : {}),
    ...(item.responseSchema !== null ? { responseSchema: item.responseSchema } : {}),
  };
}

/** 按轮次还原历史：每条用户消息后跟一条承载该轮内容块的助手消息。 */
export function toThreadMessages(snapshot: ThreadSnapshot): ThreadMessageLike[] {
  const blocksByTurn = new Map<string, StoredContentBlock[]>();
  for (const block of [...snapshot.contentBlocks].sort((a, b) => a.seq - b.seq)) {
    blocksByTurn.set(block.turnId, [...(blocksByTurn.get(block.turnId) ?? []), block]);
  }

  return snapshot.messages.flatMap((message): ThreadMessageLike[] => {
    const user: ThreadMessageLike = {
      id: message.id,
      role: "user",
      content: [{ type: "text", text: message.content }],
    };
    const blocks = blocksByTurn.get(message.id) ?? [];
    const interrupts =
      snapshot.interrupt?.turnId === message.id
        ? snapshot.interrupt.interrupts.map(toAgUiInterrupt)
        : [];
    if (blocks.length === 0 && interrupts.length === 0) {
      return [user];
    }
    // 交给 fromAgUiMessages 还原中断状态和元数据，运行时据此恢复待确认状态。
    const [assistant] = fromAgUiMessages([
      {
        id: `${message.id}:assistant`,
        role: "assistant",
        content: "",
        ...(interrupts.length > 0 ? { metadata: { custom: { agui: { interrupts } } } } : {}),
      },
    ]);
    if (!assistant) {
      throw new Error("无法还原会话历史");
    }
    return [
      user,
      {
        ...assistant,
        content: blocks.map((block) => ({
          type: "data" as const,
          id: block.id,
          name: CONTENT_BLOCK_PART,
          data: block,
        })),
      },
    ];
  });
}
