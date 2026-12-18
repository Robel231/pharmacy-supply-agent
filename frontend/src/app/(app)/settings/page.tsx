import type { Metadata } from "next";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

export const metadata: Metadata = { title: "Settings" };

// Policy semantics from the design (§3.8). These describe the levels; the tenant's
// chosen level comes from the API.
const AUTONOMY = [
  { level: 0, name: "Suggest only", text: "Every action waits for approval." },
  {
    level: 1,
    name: "Routine reorders",
    text: "Reorders below the value limit from preferred suppliers run on their own.",
  },
  {
    level: 2,
    name: "Sourcing within limits",
    text: "Requests for quotes and counter-offers within your limits also run on their own.",
  },
];

const HARD_RULES = [
  "Controlled substances always need approval.",
  "Nothing exceeds the weekly budget.",
  "A price rise above the limit needs approval.",
  "A quarantined lot is never received, sold or transferred.",
];

const LIMITS = [
  { id: "budget", label: "Weekly budget", unit: "ETB" },
  { id: "auto-limit", label: "Auto-order value limit", unit: "ETB" },
  { id: "price-rise", label: "Price rise needing approval", unit: "%" },
  { id: "counter-threshold", label: "Counter when a quote is above best recent by", unit: "%" },
  { id: "counter-rounds", label: "Counter-offer rounds, at most", unit: "rounds" },
  { id: "transfer-min", label: "Smallest transfer line worth moving", unit: "ETB" },
];

export default function SettingsPage() {
  return (
    <PageBody className="max-w-5xl">
      <PageHeader
        title="Settings"
        description="The limits the policy engine enforces. Changes apply to the next plan and are written to the audit log."
      />

      <Panel flush>
        <PendingEndpoint needs="settings" compact>
          The form below loads your current values and saves changes once the backend serves{" "}
          <span className="text-foreground">tenant settings</span>. Until then it is read-only and empty.
        </PendingEndpoint>
      </Panel>

      <fieldset disabled className="space-y-5">
        <Panel title="Autonomy" description="What the agent may do without asking">
          <div className="grid gap-3 md:grid-cols-3">
            {AUTONOMY.map((a) => (
              <div key={a.level} className="rounded-lg border p-3 opacity-80">
                <p className="text-xs font-medium text-muted-foreground">Level {a.level}</p>
                <p className="mt-0.5 text-sm font-semibold">{a.name}</p>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{a.text}</p>
              </div>
            ))}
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

        <Panel title="Budget and limits">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {LIMITS.map((l) => (
              <div key={l.id} className="space-y-1.5">
                <Label htmlFor={l.id} className="text-xs">
                  {l.label}
                </Label>
                <div className="relative">
                  <Input id={l.id} inputMode="decimal" placeholder="—" className="pr-14" />
                  <span className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-xs text-muted-foreground">
                    {l.unit}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </Panel>

        <Panel title="Service levels" description="Target chance of not running out, by value class (ABC) and demand steadiness (XYZ)">
          <div className="overflow-x-auto">
            <table className="w-full min-w-80 text-[13px]">
              <thead>
                <tr className="text-xs text-muted-foreground">
                  <th className="pb-2 text-left font-medium" />
                  <th className="pb-2 text-left font-medium">X · steady</th>
                  <th className="pb-2 text-left font-medium">Y · variable</th>
                  <th className="pb-2 text-left font-medium">Z · erratic</th>
                </tr>
              </thead>
              <tbody>
                {["A · top 80% of revenue", "B · next 15%", "C · last 5%"].map((row) => (
                  <tr key={row}>
                    <th className="py-1 pr-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground">{row}</th>
                    {["x", "y", "z"].map((c) => (
                      <td key={c} className="py-1 pr-2">
                        <Input aria-label={`${row}, ${c.toUpperCase()}`} placeholder="—" className="h-8 w-20" />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </fieldset>
    </PageBody>
  );
}
