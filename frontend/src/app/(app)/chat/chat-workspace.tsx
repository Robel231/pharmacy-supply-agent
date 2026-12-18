"use client";

import { Bot } from "lucide-react";
import { ChatComposer } from "@/components/chat";
import { PageHeader } from "@/components/page";
import { PendingEndpoint } from "@/components/states";
import { hasOperation } from "@/lib/api/client";

const CHAT_OP = "POST /api/v1/chat";

// Question shapes the planner's tools can answer (design §3.11). They are prompts, not data.
const SUGGESTIONS = [
  "Why are we ordering metformin from this supplier and not the cheaper one?",
  "What would another 10,000 birr buy this week?",
  "Which batches should move to another branch before they expire?",
  "Which orders are late, and what did the agent do about them?",
];

/**
 * The conversation column: messages with their tool-call traces, then the composer.
 * Answers stream from the planner agent; until its endpoint exists the composer is
 * disabled and says so.
 */
export function ChatWorkspace() {
  const live = hasOperation(CHAT_OP);
  return (
    <div className="mx-auto flex h-[calc(100dvh-3.5rem-3.5rem-env(safe-area-inset-bottom))] w-full max-w-3xl flex-col px-4 sm:px-6 lg:h-[calc(100dvh-3.5rem)]">
      <PageHeader
        className="py-5"
        title="Ask the agent"
        description="Answers come from the solver output, supplier scorecards and the audit log, with every tool call shown."
      />
      <div className="flex flex-1 flex-col justify-center overflow-y-auto">
        <div className="space-y-6 py-6 text-center">
          <div className="mx-auto flex size-11 items-center justify-center rounded-full border bg-card text-primary">
            <Bot aria-hidden className="size-5" />
          </div>
          <div className="mx-auto grid max-w-xl gap-2 sm:grid-cols-2">
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                type="button"
                disabled={!live}
                className="rounded-lg border bg-card px-3 py-2.5 text-left text-[13px] leading-snug text-muted-foreground shadow-xs transition-colors enabled:hover:border-foreground/20 enabled:hover:text-foreground disabled:cursor-not-allowed"
              >
                {s}
              </button>
            ))}
          </div>
          {!live && <PendingEndpoint needs="chat" compact />}
        </div>
      </div>
      <div className="pt-2 pb-4">
        <ChatComposer
          onSend={() => undefined}
          disabled={!live}
          hint={live ? "Enter to send, Shift+Enter for a new line." : "The composer turns on when the chat endpoint is live."}
        />
      </div>
    </div>
  );
}
