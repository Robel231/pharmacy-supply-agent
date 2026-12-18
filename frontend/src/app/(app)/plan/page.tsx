import { Banknote, PackageCheck, ShieldCheck, Truck } from "lucide-react";
import type { Metadata } from "next";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";

export const metadata: Metadata = { title: "Buying plan" };

export default function PlanPage() {
  return (
    <PageBody>
      <PageHeader
        title="Buying plan"
        description="The optimiser's order for this week: which lines to buy, how much and from whom, under the cash budget. Transfers between branches come first."
      />

      <KpiGrid>
        <KpiCard label="Plan spend" value={null} icon={Banknote} hint="against the weekly budget" />
        <KpiCard label="Protected sales" value={null} icon={ShieldCheck} hint="lost sales avoided" />
        <KpiCard label="Protected margin" value={null} icon={PackageCheck} hint="margin on those sales" />
        <KpiCard label="Transfers" value={null} icon={Truck} hint="routes between branches" />
      </KpiGrid>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
        <Panel title="What more cash would buy" description="Re-solved at each budget step; drag the budget to re-solve this week's plan">
          <PendingEndpoint needs={["plan", "curve"]} compact />
        </Panel>
        <Panel title="Weekly budget" description="What the plan needs against what you set">
          <PendingEndpoint needs="settings" compact />
        </Panel>
      </div>

      <Panel
        flush
        title="Plan lines"
        description="Every purchase line with its supplier, packs, cost, the value it protects, and why it was chosen"
      >
        <PendingEndpoint needs="plan" />
      </Panel>

      <Panel flush title="Transfer orders" description="One order per route, to pack and confirm on arrival">
        <PendingEndpoint needs="transfers" compact />
      </Panel>
    </PageBody>
  );
}
