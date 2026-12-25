"use client";

import { Bot, ChevronRight, CircleCheck, CircleX, Loader2, SendHorizontal, Wrench } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";
import { Markdown } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

/** One tool the agent called while answering, from the typed tool registry. */
export interface ToolCallView {
  id: string;
  name: string;
  /** Arguments as the model sent them. */
  args: Record<string, unknown>;
  /** A one-line summary of what came back. */
  summary?: string;
  /** What the tool returned, shown when the trace is opened. */
  result?: unknown;
  status: "running" | "ok" | "error";
  durationMs?: number;
}

export interface ChatMessageView {
  id: string;
  role: "user" | "assistant";
  content: string;
  toolCalls?: ToolCallView[];
  /** The assistant message is still streaming. */
  streaming?: boolean;
}

/** A collapsible trace line per tool call: name, arguments, result, timing. */
export function ToolCallTrace({ call }: { call: ToolCallView }) {
  const [open, setOpen] = useState(false);
  const StatusIcon = call.status === "running" ? Loader2 : call.status === "ok" ? CircleCheck : CircleX;
  return (
    <div className="rounded-md border bg-subtle text-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left"
      >
        <ChevronRight aria-hidden className={cn("size-3 shrink-0 text-muted-foreground transition-transform", open && "rotate-90")} />
        <Wrench aria-hidden className="size-3 shrink-0 text-muted-foreground" />
        <code className="font-mono text-[11px] font-medium">{call.name}</code>
        <span className="min-w-0 flex-1 truncate text-muted-foreground">{call.summary}</span>
        {call.durationMs != null && <span className="shrink-0 text-muted-foreground tnum">{call.durationMs} ms</span>}
        <StatusIcon
          aria-label={call.status}
          className={cn(
            "size-3.5 shrink-0",
            call.status === "running" && "animate-spin text-muted-foreground",
            call.status === "ok" && "text-success-ink",
            call.status === "error" && "text-critical-ink",
          )}
        />
      </button>
      {open && (
        <div className="divide-y border-t">
          <TracePart label="Arguments" value={call.args} />
          {call.result !== undefined && <TracePart label="Result" value={call.result} />}
        </div>
      )}
    </div>
  );
}

function TracePart({ label, value }: { label: string; value: unknown }) {
  return (
    <div className="px-2.5 py-2">
      <div className="mb-1 text-[10px] font-medium tracking-wide text-muted-foreground uppercase">{label}</div>
      <pre className="max-h-64 overflow-auto font-mono text-[11px] leading-relaxed text-muted-foreground scrollbar-thin">
        {JSON.stringify(value, null, 2)}
      </pre>
    </div>
  );
}

export function ChatMessage({ message }: { message: ChatMessageView }) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-2xl rounded-br-md bg-primary px-3.5 py-2 text-[13.5px] leading-relaxed whitespace-pre-wrap text-primary-foreground">
          {message.content}
        </div>
      </div>
    );
  }
  return (
    <div className="flex gap-3">
      <div className="flex size-7 shrink-0 items-center justify-center rounded-full border bg-card text-primary">
        <Bot aria-hidden className="size-4" />
      </div>
      <div className="min-w-0 flex-1 space-y-2 pt-0.5">
        {message.toolCalls && message.toolCalls.length > 0 && (
          <div className="space-y-1.5">
            {message.toolCalls.map((c) => (
              <ToolCallTrace key={c.id} call={c} />
            ))}
          </div>
        )}
        {message.content ? (
          <Markdown text={message.content} className="text-[13.5px] leading-relaxed" />
        ) : (
          message.streaming && (
            <p className="flex items-center gap-2 text-[13.5px] text-muted-foreground">
              <span aria-hidden className="size-1.5 animate-pulse rounded-full bg-primary" />
              {message.toolCalls?.some((c) => c.status === "running") ? "Checking the records…" : "Thinking…"}
            </p>
          )
        )}
      </div>
    </div>
  );
}

export function ChatComposer({
  onSend,
  disabled,
  busy,
  placeholder = "Ask about the plan, a supplier, an order…",
  hint,
}: {
  onSend: (text: string) => void;
  disabled?: boolean;
  busy?: boolean;
  placeholder?: string;
  hint?: string;
}) {
  const [text, setText] = useState("");
  const send = () => {
    const t = text.trim();
    if (!t || disabled || busy) return;
    onSend(t);
    setText("");
  };
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    send();
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };
  return (
    <form onSubmit={onSubmit} className="space-y-1.5">
      <div className="flex items-end gap-2 rounded-xl border bg-card p-2 shadow-xs focus-within:ring-2 focus-within:ring-ring/40">
        <Textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={placeholder}
          disabled={disabled}
          rows={1}
          aria-label="Message"
          className="max-h-40 min-h-9 resize-none border-0 bg-transparent px-1.5 py-1.5 text-[13.5px] shadow-none focus-visible:ring-0 dark:bg-transparent"
        />
        <Button type="submit" size="icon" disabled={disabled || busy || !text.trim()} aria-label="Send">
          {busy ? <Loader2 className="animate-spin" /> : <SendHorizontal />}
        </Button>
      </div>
      {hint && <p className="px-1 text-[11px] text-muted-foreground">{hint}</p>}
    </form>
  );
}
