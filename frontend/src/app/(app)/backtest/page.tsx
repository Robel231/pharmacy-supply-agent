import { Archive, Clock, PackageX, TrendingDown } from "lucide-react";
import type { Metadata } from "next";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";

export const metadata: Metadata = { title: "Backtest" };

export default function BacktestPage() {
  return (
    <PageBody>
      <PageHeader
        title="Backtest"
        description="The last 90 days replayed day by day on the same demand: the agent's policy against a pharmacist ordering by habit (fixed min/max, one preferred supplier). Change the service level or budget to re-run."
      />
      <Panel title="Scenario" description="Service level target and weekly budget for the agent arm">
        <PendingEndpoint needs="backtest" compact />
      </Panel>
      <KpiGrid>
        <KpiCard label="Lost sales" value={null} icon={TrendingDown} hint="agent vs baseline" />
        <KpiCard label="Stockout days, A items" value={null} icon={PackageX} hint="agent vs baseline" />
        <KpiCard label="Expired value" value={null} icon={Archive} hint="agent vs baseline" />
        <KpiCard label="Staff hours" value={null} icon={Clock} hint="ordering and chasing" />
      </KpiGrid>
      <div className="grid gap-5 xl:grid-cols-2">
        <Panel title="Stock value over time" description="Cash tied up in stock, both arms">
          <PendingEndpoint needs="backtest" compact />
        </Panel>
        <Panel title="Where the savings come from" description="Lost sales, expiry and holding cost, by arm">
          <PendingEndpoint needs="backtest" compact />
        </Panel>
      </div>
    </PageBody>
  );
}
