import { api, ApiError, unwrap } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type ChatReply = Schemas["ChatOut"];
export type ChatEvent =
  | Schemas["ChatStart"]
  | Schemas["ChatToolStart"]
  | Schemas["ChatToolEnd"]
  | Schemas["ChatText"]
  | Schemas["ChatTextReset"]
  | Schemas["ChatDone"]
  | Schemas["ChatFailed"];

/** The server pings every 15 s, so a longer silence means the connection is gone. */
const SILENCE_MS = 40_000;
/** How long to look for an answer the server may still be finishing after the connection dropped. */
const FIND_MS = 40_000;
/** Tools that change something: a question that ran one is not asked again on its own. */
const CHANGES = new Set(["approve_action", "reject_action"]);

/** Nothing was saved on the server: it said so itself. */
class RolledBack extends Error {}

async function* readEvents(body: ReadableStream<Uint8Array>, onSilence: () => void): AsyncGenerator<ChatEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const timer = setTimeout(onSilence, SILENCE_MS);
      const { done, value } = await reader.read().finally(() => clearTimeout(timer));
      if (done) return;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        const data = frame.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
        if (data) yield JSON.parse(data) as ChatEvent; // a frame without data is a keep-alive
      }
    }
  } finally {
    void reader.cancel().catch(() => {});
  }
}

/** The saved answer to the newest question of a conversation, once the server has it. */
async function findAnswer(conversationId: string, message: string, turnsBefore: number): Promise<ChatReply | null> {
  const until = Date.now() + FIND_MS;
  while (Date.now() < until) {
    await new Promise((r) => setTimeout(r, 2000));
    const rows = await unwrap(
      api.GET("/api/v1/chat/{conversation_id}", { params: { path: { conversation_id: conversationId } } }),
    ).catch(() => []);
    const [question, answer] = rows.slice(-2);
    if (rows.length > turnsBefore * 2 && question?.content === message && answer?.role === "assistant") {
      return { conversation_id: conversationId, answer: answer.content, tool_calls: answer.tool_calls, tokens_in: 0, tokens_out: 0 };
    }
  }
  return null;
}

/**
 * Ask one question and follow the answer as it is made. When the stream cannot be opened
 * the question goes through the normal request; when it breaks half way, the answer the
 * server finished anyway is fetched first, so a question is not run twice.
 * `onRestart` means: forget the events so far.
 */
export async function askAgent(
  { message, conversationId, turnsBefore }: { message: string; conversationId: string; turnsBefore: number },
  onEvent: (event: ChatEvent) => void,
  onRestart: () => void,
): Promise<ChatReply> {
  const body = { message, conversation_id: conversationId };
  let started = false;
  let changed = false;
  try {
    const abort = new AbortController();
    const stream = (await unwrap(
      api.POST("/api/v1/chat/stream", { body, parseAs: "stream", signal: abort.signal }),
    )) as ReadableStream<Uint8Array> | null | undefined;
    if (!stream) throw new Error("no stream");
    for await (const event of readEvents(stream, () => abort.abort())) {
      if (event.type === "start") started = true;
      if (event.type === "tool_start" && CHANGES.has(event.name)) changed = true;
      if (event.type === "done") return event.reply;
      if (event.type === "error") throw new RolledBack(event.message);
      onEvent(event);
    }
    throw new Error("the stream ended early");
  } catch (err) {
    if (err instanceof ApiError && [401, 403, 422, 429].includes(err.status)) throw err; // the same either way
    if (started && !(err instanceof RolledBack)) {
      const saved = await findAnswer(conversationId, message, turnsBefore);
      if (saved) return saved;
    }
    if (changed) throw new Error("the connection broke while it was deciding an action. Check Approvals before asking again.");
    onRestart();
    return unwrap(api.POST("/api/v1/chat", { body }));
  }
}
