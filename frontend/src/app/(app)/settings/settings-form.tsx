"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Lock, Save, Undo2 } from "lucide-react";
import { type FormEvent, useMemo, useState } from "react";
import { toast } from "sonner";
import { Panel } from "@/components/page";
import { EmptyState, ErrorState, LoadingRows } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, api, unwrap } from "@/lib/api/client";
import { qk, useSettings } from "@/lib/api/queries";
import type { SettingsIn, SettingsOut } from "@/lib/api/types";
import { formatPercent } from "@/lib/format";
import { cn } from "@/lib/utils";

// Policy semantics from the design (§3.8); the tenant's level comes from the API.
const AUTONOMY = [
  { level: 0, name: "Suggest only", text: "Every action waits for approval." },
  { level: 1, name: "Routine reorders", text: "Reorders below the value limit from preferred suppliers run on their own." },
  { level: 2, name: "Sourcing within limits", text: "Requests for quotes and counter-offers within your limits also run on their own." },
];

const HARD_RULES = [
  "Controlled substances always need approval.",
  "Nothing exceeds the weekly budget.",
  "A price rise above the limit needs approval.",
  "A quarantined lot is never received, sold or transferred.",
];

type Key = Exclude<keyof SettingsIn, "autonomy_level">;
type Kind = "etb" | "pct" | "int" | "decimal";

interface Field {
  key: Key;
  label: string;
  unit: string;
  kind: Kind;
  hint?: string;
}

const GROUPS: { title: string; description: string; fields: Field[] }[] = [
  {
    title: "Budget and value limits",
    description: "Money the agent may commit, and above which it must ask",
    fields: [
      { key: "weekly_budget", label: "Weekly budget", unit: "ETB", kind: "etb" },
      { key: "auto_order_value_limit", label: "Auto-order value limit", unit: "ETB", kind: "etb", hint: "Purchase orders above this always wait for approval." },
      { key: "rfq_value_limit", label: "Request-for-quote value limit", unit: "ETB", kind: "etb" },
      { key: "transfer_min_protected", label: "Smallest transfer worth moving", unit: "ETB", kind: "etb", hint: "Sales a transfer line must protect." },
    ],
  },
  {
    title: "Prices and negotiation",
    description: "When a price needs you, and how hard the agent bargains",
    fields: [
      { key: "price_rise_approval_pct", label: "Price rise needing approval", unit: "%", kind: "pct" },
      { key: "counter_offer_threshold_pct", label: "Counter when above best recent price by", unit: "%", kind: "pct" },
      { key: "counter_offer_max_rounds", label: "Counter-offer rounds, at most", unit: "rounds", kind: "int" },
      { key: "price_stale_days", label: "Price list is stale after", unit: "days", kind: "int" },
    ],
  },
  {
    title: "Planning",
    description: "Inputs to the buying-plan optimiser",
    fields: [
      { key: "essential_weight", label: "Weight on essential medicines", unit: "×", kind: "decimal", hint: "Multiplies the value of protecting an essential medicine." },
      { key: "min_sell_margin_days", label: "Shelf life left at sale, at least", unit: "days", kind: "int" },
      { key: "transfer_max_lines_per_route", label: "Transfer lines per route, at most", unit: "lines", kind: "int" },
    ],
  },
  {
    title: "Supplier follow-up",
    description: "How long the agent waits, and how often it chases",
    fields: [
      { key: "rfq_response_hours", label: "Quote replies due within", unit: "hours", kind: "int" },
      { key: "follow_up_after_hours", label: "Follow up an unanswered order after", unit: "hours", kind: "int" },
      { key: "max_follow_ups", label: "Follow-ups, at most", unit: "emails", kind: "int" },
      { key: "late_grace_days", label: "Delivery counts as late after", unit: "days", kind: "int", hint: "Grace days past the promised date." },
    ],
  },
];

const FIELDS = GROUPS.flatMap((g) => g.fields);

type Draft = Record<Key, string> & { autonomy_level: number };

function toDraft(s: SettingsOut): Draft {
  const d = { autonomy_level: s.autonomy_level } as Draft;
  for (const f of FIELDS) {
    const v = s[f.key];
    // money is integer santim in the API; the form edits birr
    d[f.key] = f.kind === "etb" ? String(v / 100) : String(v);
  }
  return d;
}

/** Turn the edited text back into API values; returns field errors when a value is not valid. */
function toPayload(draft: Draft, base: SettingsOut): { body: SettingsIn; errors: Partial<Record<Key, string>> } {
  const body: SettingsIn = {};
  const errors: Partial<Record<Key, string>> = {};
  for (const f of FIELDS) {
    const raw = draft[f.key].trim().replace(/,/g, "");
    const n = Number(raw);
    if (raw === "" || !Number.isFinite(n) || n < 0) {
      errors[f.key] = "Enter a number, zero or more.";
      continue;
    }
    if (f.kind === "int" && !Number.isInteger(n)) {
      errors[f.key] = "Enter a whole number.";
      continue;
    }
    if (f.kind === "pct" && n > 100) {
      errors[f.key] = "At most 100%.";
      continue;
    }
    const value = f.kind === "etb" ? Math.round(n * 100) : n;
    if (value !== base[f.key]) body[f.key] = value;
  }
  if (draft.autonomy_level !== base.autonomy_level) body.autonomy_level = draft.autonomy_level;
  return { body, errors };
}

function SettingsEditor({ settings }: { settings: SettingsOut }) {
  const qc = useQueryClient();
  const initial = useMemo(() => toDraft(settings), [settings]);
  const [draft, setDraft] = useState<Draft>(initial);
  const [errors, setErrors] = useState<Partial<Record<Key, string>>>({});

  const dirty = FIELDS.some((f) => draft[f.key] !== initial[f.key]) || draft.autonomy_level !== initial.autonomy_level;

  const save = useMutation({
    mutationFn: (body: SettingsIn) => unwrap(api.PUT("/api/v1/settings", { body })),
    onSuccess: (out) => {
      qc.setQueryData(qk.settings, out);
      setDraft(toDraft(out));
      void qc.invalidateQueries({ queryKey: qk.audit });
      toast.success("Settings saved. They apply to the next plan.");
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Settings were not saved"),
  });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const { body, errors: errs } = toPayload(draft, settings);
    setErrors(errs);
    if (Object.keys(errs).length > 0) {
      toast.error("Some values need fixing before saving.");
      return;
    }
    if (Object.keys(body).length === 0) return;
    save.mutate(body);
  };

  const levels = Object.entries(settings.service_levels)
    .filter((e): e is [string, number] => typeof e[1] === "number")
    .reduce<Record<string, number>>((acc, [k, v]) => ({ ...acc, [k]: v }), {});

  return (
    <form onSubmit={onSubmit} className="space-y-5 pb-20">
      <Panel title="Autonomy" description="What the agent may do without asking">
        <div role="radiogroup" aria-label="Autonomy level" className="grid gap-3 md:grid-cols-3">
          {AUTONOMY.map((a) => {
            const on = draft.autonomy_level === a.level;
            return (
              <button
                key={a.level}
                type="button"
                role="radio"
                aria-checked={on}
                onClick={() => setDraft((d) => ({ ...d, autonomy_level: a.level }))}
                className={cn(
                  "rounded-lg border p-3 text-left transition-colors hover:border-foreground/25",
                  on && "border-primary bg-primary/5 ring-1 ring-primary",
                )}
              >
                <p className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                  Level {a.level}
                  {on && <span className="text-primary">Current</span>}
                </p>
                <p className="mt-0.5 text-sm font-semibold">{a.name}</p>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{a.text}</p>
              </button>
            );
          })}
        </div>
        <div className="mt-4 rounded-lg bg-subtle p-3">
          <p className="text-xs font-medium">Hard rules at every level</p>
          <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
            {HARD_RULES.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </div>
      </Panel>

      {GROUPS.map((g) => (
        <Panel key={g.title} title={g.title} description={g.description}>
          <div className="grid gap-4 sm:grid-cols-2">
            {g.fields.map((f) => {
              const err = errors[f.key];
              return (
                <div key={f.key} className="space-y-1.5">
                  <Label htmlFor={f.key} className="text-xs">
                    {f.label}
                  </Label>
                  <div className="relative">
                    <Input
                      id={f.key}
                      inputMode={f.kind === "int" ? "numeric" : "decimal"}
                      value={draft[f.key]}
                      onChange={(e) => setDraft((d) => ({ ...d, [f.key]: e.target.value }))}
                      aria-invalid={err ? true : undefined}
                      aria-describedby={err || f.hint ? `${f.key}-note` : undefined}
                      className="pr-16 tnum"
                    />
                    <span className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-xs text-muted-foreground">
                      {f.unit}
                    </span>
                  </div>
                  {(err || f.hint) && (
                    <p id={`${f.key}-note`} className={cn("text-[11px]", err ? "text-critical-ink" : "text-muted-foreground")}>
                      {err ?? f.hint}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </Panel>
      ))}

      <Panel
        title="Service levels"
        description={`Target chance of not running out, by value class (ABC) and demand steadiness (XYZ). Review period ${settings.review_period_days} days. Set by the system; not editable here.`}
      >
        <div className="overflow-x-auto">
          <table className="w-full min-w-72 text-[13px]">
            <thead>
              <tr className="text-xs text-muted-foreground">
                <th className="pb-2 text-left font-medium" />
                <th className="pb-2 text-left font-medium">X · steady</th>
                <th className="pb-2 text-left font-medium">Y · variable</th>
                <th className="pb-2 text-left font-medium">Z · erratic</th>
              </tr>
            </thead>
            <tbody>
              {[
                ["A", "A · top 80% of revenue"],
                ["B", "B · next 15%"],
                ["C", "C · last 5%"],
              ].map(([abc, label]) => (
                <tr key={abc}>
                  <th className="py-1.5 pr-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground">{label}</th>
                  {["X", "Y", "Z"].map((xyz) => {
                    const v = levels[`${abc}${xyz}`];
                    return (
                      <td key={xyz} className="py-1.5 pr-2 tnum">
                        {v != null ? formatPercent(v, Number.isInteger(Math.round(v * 1000) / 10) ? 0 : 1) : "–"}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <div
        className={cn(
          "sticky bottom-16 z-20 flex items-center justify-end gap-2 rounded-xl border bg-card/95 p-2.5 shadow-sm backdrop-blur transition-opacity lg:bottom-4",
          !dirty && "pointer-events-none opacity-0",
        )}
        aria-hidden={!dirty}
      >
        <span className="mr-auto pl-1.5 text-xs text-muted-foreground">Unsaved changes</span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          tabIndex={dirty ? 0 : -1}
          onClick={() => {
            setDraft(initial);
            setErrors({});
          }}
        >
          <Undo2 /> Discard
        </Button>
        <Button type="submit" size="sm" tabIndex={dirty ? 0 : -1} disabled={save.isPending}>
          <Save /> {save.isPending ? "Saving…" : "Save changes"}
        </Button>
      </div>
    </form>
  );
}

/** Tenant policy settings: loads the current values and saves only what changed. Owner only. */
export function SettingsForm() {
  const q = useSettings();
  if (q.isPending)
    return (
      <Panel flush>
        <LoadingRows rows={6} />
      </Panel>
    );
  if (q.isError) {
    if (q.error instanceof ApiError && q.error.status === 403)
      return (
        <Panel flush>
          <EmptyState icon={Lock} title="Only the owner can change settings">
            The limits the agent works within are set by the pharmacy owner.
          </EmptyState>
        </Panel>
      );
    return (
      <Panel flush>
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      </Panel>
    );
  }
  // remount when the server copy changes, so the draft starts from it
  return <SettingsEditor key={JSON.stringify(q.data)} settings={q.data} />;
}
