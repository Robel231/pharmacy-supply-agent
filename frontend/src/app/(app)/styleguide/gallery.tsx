"use client";

import { FlaskConical, PiggyBank, ShieldCheck, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { ActionCard } from "@/components/action-card";
import { BudgetSlider } from "@/components/budget-slider";
import { ForecastChart } from "@/components/charts/forecast-chart";
import { MarginalValueCurve } from "@/components/charts/marginal-value-curve";
import { StackedBarChart } from "@/components/charts/stacked-bar-chart";
import { SupplierScorecard } from "@/components/charts/supplier-scorecard";
import { TrendChart } from "@/components/charts/trend-chart";
import { ChatComposer, ChatMessage } from "@/components/chat";
import { type Column, DataTable } from "@/components/data-table";
import { EmailThread } from "@/components/email-thread";
import { EventTimeline } from "@/components/event-timeline";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { InvoiceDropzone, DifferenceBadge } from "@/components/receiving";
import { EmptyState, ErrorState, LoadingRows, PendingEndpoint } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { ApiError } from "@/lib/api/client";
import { formatETB } from "@/lib/format";
import { ACTION_STATUS, expiryMeta, PO_STATUS, type Tone } from "@/lib/status";
import {
  SAMPLE_ACTION,
  SAMPLE_CHAT,
  SAMPLE_EMAILS,
  SAMPLE_EVENTS,
  SAMPLE_RISK,
  SAMPLE_SCORE,
  sampleCurve,
  sampleForecast,
  sampleTrend,
} from "./sample-data";

interface SampleRow {
  id: number;
  product: string;
  supplier: string;
  packs: number;
  cost: number;
  protectedValue: number;
  daysLeft: number;
}

const ROWS: SampleRow[] = [
  { id: 1, product: "Amoxicillin 500 mg caps ×100", supplier: "Supplier A", packs: 12, cost: 1_416_000, protectedValue: 3_210_000, daysLeft: 410 },
  { id: 2, product: "Metformin 500 mg tabs ×100", supplier: "Supplier B", packs: 20, cost: 980_000, protectedValue: 2_480_000, daysLeft: 74 },
  { id: 3, product: "ORS sachets ×50", supplier: "Supplier C", packs: 30, cost: 540_000, protectedValue: 1_960_000, daysLeft: 41 },
  { id: 4, product: "Paracetamol 500 mg tabs ×1000", supplier: "Supplier A", packs: 6, cost: 612_000, protectedValue: 1_100_000, daysLeft: 22 },
  { id: 5, product: "Insulin NPH 100 IU/ml 10 ml", supplier: "Supplier D", packs: 4, cost: 1_880_000, protectedValue: 4_050_000, daysLeft: 118 },
];

const COLUMNS: Column<SampleRow>[] = [
  { id: "product", header: "Product", cell: (r) => r.product, sortValue: (r) => r.product, primary: true },
  { id: "supplier", header: "Supplier", cell: (r) => r.supplier, sortValue: (r) => r.supplier },
  { id: "packs", header: "Packs", cell: (r) => r.packs, sortValue: (r) => r.packs, align: "right" },
  { id: "cost", header: "Cost", cell: (r) => formatETB(r.cost), sortValue: (r) => r.cost, align: "right" },
  { id: "protected", header: "Protects", cell: (r) => formatETB(r.protectedValue), sortValue: (r) => r.protectedValue, align: "right" },
  { id: "expiry", header: "Expiry", cell: (r) => <StatusBadge meta={expiryMeta(r.daysLeft)} />, sortValue: (r) => r.daysLeft },
];

const TONES: Tone[] = ["critical", "serious", "warning", "pending", "info", "success", "neutral"];

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">{title}</h2>
      {children}
    </section>
  );
}

export function Gallery() {
  const [budget, setBudget] = useState(6_000_000);
  const [file, setFile] = useState<File | null>(null);
  const forecast = sampleForecast();
  const curve = sampleCurve();

  return (
    <PageBody>
      <PageHeader title="Styleguide" description="Every shared component, for design review." />
      <div className="flex items-start gap-2.5 rounded-lg border border-warning/35 bg-warning/10 px-3 py-2.5 text-[13px] text-warning-ink">
        <FlaskConical aria-hidden className="mt-0.5 size-4 shrink-0" />
        <p>
          <span className="font-medium">Sample data.</span> Everything on this page is generated for component review and is
          not from the backend. This page is not in the navigation and is off in production builds.
        </p>
      </div>

      <Section title="Status vocabulary">
        <div className="flex flex-wrap gap-2">
          {TONES.map((t) => (
            <StatusBadge key={t} tone={t} label={t} size="md" />
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          {Object.values(PO_STATUS).map((m) => (
            <StatusBadge key={m.label} meta={m} />
          ))}
          {Object.values(ACTION_STATUS).map((m) => (
            <StatusBadge key={`a-${m.label}`} meta={m} />
          ))}
          <DifferenceBadge kind="short_dated" />
          <DifferenceBadge kind="price_above_confirmed" />
        </div>
      </Section>

      <Section title="Metric cards">
        <KpiGrid>
          <KpiCard label="Saved this month" value="ETB 48,300" icon={PiggyBank} delta={{ label: "+ETB 6,100", direction: "up", good: true, versus: "vs last month" }} trend={[3, 4, 4, 5, 7, 6, 8, 9, 9, 11]} />
          <KpiCard label="Stockout risk, A items" value="7" tone="critical" icon={TriangleAlert} delta={{ label: "−3", direction: "down", good: true, versus: "vs yesterday" }} />
          <KpiCard label="Protected sales" value="ETB 312K" icon={ShieldCheck} hint="this week's plan" />
          <KpiCard label="No data yet" value={null} hint="value is null, not zero" />
        </KpiGrid>
      </Section>

      <Section title="Charts">
        <div className="grid gap-5 xl:grid-cols-2">
          <MarginalValueCurve points={curve} budget={budget} needed={11_100_000} />
          <ForecastChart {...forecast} wape={0.21} title="Demand forecast · sample product" />
          <StackedBarChart
            title="Stock value by risk"
            subtitle="Per branch"
            orientation="rows"
            format="etb"
            data={SAMPLE_RISK}
            series={[
              { key: "critical", label: "Stockout risk", slot: 7 },
              { key: "low", label: "Below reorder point", slot: 3 },
              { key: "ok", label: "Healthy", slot: 0 },
            ]}
          />
          <TrendChart
            title="Stock value: agent vs baseline"
            format="etb"
            data={sampleTrend()}
            series={[
              { key: "agent", label: "Agent", slot: 0 },
              { key: "baseline", label: "Habit baseline", slot: 1 },
            ]}
            dashed={["baseline"]}
          />
        </div>
        <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
          <SupplierScorecard name="Supplier A" subtitle="Cheap but slow" badge={<StatusBadge tone="warning" label="Watch" />} metrics={SAMPLE_SCORE} footer="Median across 6 suppliers shown as a tick." />
          <Panel title="Budget slider">
            <BudgetSlider value={budget} onChange={setBudget} max={16_000_000} needed={11_100_000} saved={6_000_000} />
          </Panel>
        </div>
      </Section>

      <Section title="Data table">
        <Panel flush>
          <DataTable
            rows={ROWS}
            columns={COLUMNS}
            getRowId={(r) => r.id}
            filterText={(r) => `${r.product} ${r.supplier}`}
            filterPlaceholder="Filter products or suppliers…"
            initialSort={{ id: "protected", dir: "desc" }}
            maxHeight={320}
            onRowClick={(r) => toast.info(r.product)}
          />
        </Panel>
      </Section>

      <Section title="Action card, timeline, email thread">
        <div className="grid gap-5 xl:grid-cols-2">
          <div className="space-y-5">
            <ActionCard
              action={SAMPLE_ACTION}
              defaultOpen
              onApprove={() => toast.success("Approved (sample, nothing sent)")}
              onReject={(_, reason) => toast.message(`Rejected (sample)${reason ? `: ${reason}` : ""}`)}
            />
            <Panel title="Timeline">
              <EventTimeline events={SAMPLE_EVENTS} />
            </Panel>
          </div>
          <Panel title="Email thread">
            <EmailThread messages={SAMPLE_EMAILS} />
          </Panel>
        </div>
      </Section>

      <Section title="Chat">
        <Panel>
          <div className="space-y-5">
            {SAMPLE_CHAT.map((m) => (
              <ChatMessage key={m.id} message={m} />
            ))}
            <ChatMessage message={{ id: "s", role: "assistant", content: "Streaming", streaming: true, toolCalls: [{ id: "r", name: "read_stock", args: {}, status: "running" }] }} />
            <ChatComposer onSend={(t) => toast.message(`Would send: ${t}`)} hint="Enter to send, Shift+Enter for a new line." />
          </div>
        </Panel>
      </Section>

      <Section title="States">
        <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-4">
          <Panel title="Empty"><EmptyState compact title="No orders in this state">Orders move here when a supplier confirms.</EmptyState></Panel>
          <Panel title="Error"><ErrorState compact error={new ApiError(502, "Bad gateway")} onRetry={() => undefined} /></Panel>
          <Panel title="Loading" flush><LoadingRows rows={4} /></Panel>
          <Panel title="Pending endpoint"><PendingEndpoint compact needs="plan" /></Panel>
        </div>
      </Section>

      <Section title="Invoice upload">
        <Panel className="max-w-md">
          <InvoiceDropzone file={file} onFile={setFile} />
        </Panel>
      </Section>
    </PageBody>
  );
}
