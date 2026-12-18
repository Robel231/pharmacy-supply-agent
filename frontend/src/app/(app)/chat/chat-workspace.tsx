"use client";

import { useMutation } from "@tanstack/react-query";
import { Bot, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ChatComposer, ChatMessage, type ChatMessageView, type ToolCallView } from "@/components/chat";
import { PageHeader } from "@/components/page";
import { Button } from "@/components/ui/button";
import { api, unwrap } from "@/lib/api/client";
import type { ToolCallOut } from "@/lib/api/types";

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

function toToolViews(calls: ToolCallOut[], key: string): ToolCallView[] {
  return calls.map((c, i) => ({
    id: `${key}-${i}`,
    name: c.name,
    args: c.args,
    summary: summarise(c.result),
    result: c.result ?? undefined,
    status: c.result && typeof c.result.error === "string" ? "error" : "ok",
  }));
}

/**
 * Questions to the planner agent. It answers from its typed tools (plan lines,
 * scorecards, actions, audit), and every tool call it made is shown above the answer.
 */
export function ChatWorkspace() {
  const [messages, setMessages] = useState<ChatMessageView[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const send = useMutation({
    mutationFn: (message: string) => unwrap(api.POST("/api/v1/chat", { body: { message, conversation_id: conversationId } })),
    onMutate: (message) => {
      const n = Date.now();
      setMessages((m) => [
        ...m,
        { id: `u${n}`, role: "user", content: message },
        { id: "pending", role: "assistant", content: "Working through the plan and the records…", streaming: true },
      ]);
    },
    onSuccess: (out) => {
      setConversationId(out.conversation_id);
      const key = `a${Date.now()}`;
      setMessages((m) => [
        ...m.filter((x) => x.id !== "pending"),
        { id: key, role: "assistant", content: out.answer, toolCalls: toToolViews(out.tool_calls, key) },
      ]);
    },
    onError: (err) => {
      setMessages((m) => [
        ...m.filter((x) => x.id !== "pending"),
        { id: `e${Date.now()}`, role: "assistant", content: `The agent could not answer: ${err.message}` },
      ]);
    },
  });

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length]);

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
                setConversationId(null);
              }}
            >
              <RotateCcw /> New conversation
            </Button>
          )
        }
      />
      <div className="flex flex-1 flex-col overflow-y-auto scrollbar-thin" aria-live="polite">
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
            <div ref={bottom} />
          </div>
        )}
      </div>
      <div className="pt-2 pb-4">
        <ChatComposer onSend={(t) => send.mutate(t)} busy={send.isPending} hint="Enter to send, Shift+Enter for a new line." />
      </div>
    </div>
  );
}
