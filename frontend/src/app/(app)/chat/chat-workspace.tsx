"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Bot, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ChatComposer, ChatMessage, type ChatMessageView, type ToolCallView } from "@/components/chat";
import { PageHeader } from "@/components/page";
import { Button } from "@/components/ui/button";
import { askAgent, type ChatEvent, type ChatReply } from "@/lib/api/chat-stream";
import type { ToolCallOut } from "@/lib/api/types";

/** `crypto.randomUUID` exists only on HTTPS and localhost; the demo is also opened by address on a phone. */
function newId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

const SUGGESTIONS = [
  "Why are we buying from this week's top supplier and not the cheaper one?",
  "What would another 10,000 birr buy this week?",
  "Which actions are waiting for my approval, and why were they held?",
  "Which orders are overdue, and what did the agent do about them?",
];

function summarise(result: ToolCallOut["result"]): string | undefined {
  if (!result) return undefined;
  const entries = Object.entries(result);
  const list = entries.find(([, v]) => Array.isArray(v));
  if (list) return `${(list[1] as unknown[]).length} ${list[0].replace(/_/g, " ")}`;
  const err = result.error;
  if (typeof err === "string") return err;
  return `${entries.length} fields`;
}

/** How one call ended. A call read back from the saved conversation has no result stored. */
function ended(result: ToolCallOut["result"]): Pick<ToolCallView, "summary" | "result" | "status"> {
  return {
    summary: summarise(result),
    result: result ?? undefined,
    status: result && typeof result.error === "string" ? "error" : "ok",
  };
}

/** The message while the agent works on it, after one more event. */
function follow(m: ChatMessageView, e: ChatEvent): ChatMessageView {
  const calls = m.toolCalls ?? [];
  switch (e.type) {
    case "tool_start":
      return { ...m, toolCalls: [...calls, { id: `${m.id}-${e.index}`, name: e.name, args: e.args, status: "running" }] };
    case "tool_end":
      return { ...m, toolCalls: calls.map((c, i) => (i === e.index ? { ...c, ...ended(e.result), durationMs: e.ms } : c)) };
    case "text":
      return { ...m, content: m.content + e.delta };
    case "text_reset":
      return { ...m, content: "" };
    default:
      return m;
  }
}

/** The finished message: the saved answer, with the timings (and results) seen on the way. */
function finish(m: ChatMessageView, reply: ChatReply): ChatMessageView {
  const toolCalls = reply.tool_calls.map((c, i): ToolCallView => {
    const seen = m.toolCalls?.[i];
    const result = c.result ?? (seen?.result as ToolCallOut["result"]);
    return { id: `${m.id}-${i}`, name: c.name, args: c.args, durationMs: seen?.durationMs, ...ended(result) };
  });
  return { ...m, content: reply.answer, toolCalls, streaming: false };
}

/**
 * Questions to the planner agent. It answers from its typed tools (plan lines,
 * scorecards, actions, audit). Each tool call shows when it starts and when it is done,
 * and the answer appears while it is written.
 */
export function ChatWorkspace() {
  const [messages, setMessages] = useState<ChatMessageView[]>([]);
  const conversation = useRef({ id: "", turns: 0 });
  const scroller = useRef<HTMLDivElement>(null);
  const follows = useRef(true);
  const qc = useQueryClient();

  const send = useMutation({
    mutationFn: async (message: string) => {
      const conv = conversation.current;
      conv.id ||= newId();
      const id = newId();
      const blank: ChatMessageView = { id, role: "assistant", content: "", streaming: true };
      const change = (f: (m: ChatMessageView) => ChatMessageView) =>
        setMessages((all) => all.map((m) => (m.id === id ? f(m) : m)));
      follows.current = true;
      setMessages((m) => [...m, { id: `${id}-q`, role: "user", content: message }, blank]);
      try {
        const reply = await askAgent(
          { message, conversationId: conv.id, turnsBefore: conv.turns },
          (e) => change((m) => follow(m, e)),
          () => change(() => blank),
        );
        conv.turns += 1;
        change((m) => finish(m, reply));
        if (reply.tool_calls.some((c) => c.name === "approve_action" || c.name === "reject_action")) {
          for (const key of [["actions"], ["orders"], ["rfqs"], ["audit"], ["briefings"]]) void qc.invalidateQueries({ queryKey: key });
        }
      } catch (err) {
        const why = err instanceof Error ? err.message : "unknown error";
        change((m) => ({ ...m, content: `The agent could not answer: ${why}`, streaming: false, toolCalls: undefined }));
      }
    },
  });

  // Keep the newest text in view, unless the reader has scrolled up to read something.
  useEffect(() => {
    const el = scroller.current;
    if (el && follows.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const empty = messages.length === 0;
  return (
    <div className="mx-auto flex h-[calc(100dvh-3.5rem-3.5rem-env(safe-area-inset-bottom))] w-full max-w-3xl flex-col px-4 sm:px-6 lg:h-[calc(100dvh-3.5rem)]">
      <PageHeader
        className="py-5"
        title="Ask the agent"
        description="Answers come from the solver output, supplier scorecards and the audit log, with every tool call shown."
        actions={
          !empty && (
            <Button
              variant="ghost"
              size="sm"
              disabled={send.isPending}
              onClick={() => {
                setMessages([]);
                conversation.current = { id: "", turns: 0 };
              }}
            >
              <RotateCcw /> New conversation
            </Button>
          )
        }
      />
      <div
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          follows.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        }}
        className="flex flex-1 flex-col overflow-y-auto scrollbar-thin"
        aria-live="polite"
        aria-busy={send.isPending}
      >
        {empty ? (
          <div className="my-auto space-y-6 py-6 text-center">
            <div className="mx-auto flex size-11 items-center justify-center rounded-full border bg-card text-primary">
              <Bot aria-hidden className="size-5" />
            </div>
            <div className="mx-auto grid max-w-xl gap-2 sm:grid-cols-2">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => send.mutate(s)}
                  className="rounded-lg border bg-card px-3 py-2.5 text-left text-[13px] leading-snug text-muted-foreground shadow-xs transition-colors hover:border-foreground/20 hover:text-foreground"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-5 py-4">
            {messages.map((m) => (
              <ChatMessage key={m.id} message={m} />
            ))}
          </div>
        )}
      </div>
      <div className="pt-2 pb-4">
        <ChatComposer onSend={(t) => send.mutate(t)} busy={send.isPending} hint="Enter to send, Shift+Enter for a new line." />
      </div>
    </div>
  );
}
