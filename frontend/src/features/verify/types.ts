export type Identity = {
  id: string;
  displayName: string;
  role: string;
};

export type ContentBlock = {
  id: string;
  kind: "conclusion" | "evidence" | "clarification" | "step";
  title: string;
  body: string;
  extra?: Record<string, unknown>;
};

export type ThreadSnapshot = {
  threadId: string;
  messages: { id: string; role: string; content: string }[];
  contentBlocks: ContentBlock[];
  interrupt: { interrupts?: unknown[] } | null;
};
