import type { Metadata } from "next";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";

export const metadata: Metadata = { title: "Expiry & recalls" };

export default function ExpiryPage() {
  return (
    <PageBody>
      <PageHeader
        title="Expiry & recalls"
        description="Batches unlikely to sell before they expire, with the best action for each (transfer, return within the supplier's window, discount, write off), and recall notices matched by ingredient and lot."
      />
      <div className="grid gap-5 xl:grid-cols-2">
        <Panel flush title="Expiry risk" description="Chance each batch sells in time, from the forecast; return deadlines first">
          <PendingEndpoint needs="expiry" />
        </Panel>
        <Panel flush title="Recalls" description="openFDA enforcement notices matched to batches received; matched lots are quarantined in every branch">
          <PendingEndpoint needs="recalls" />
        </Panel>
      </div>
    </PageBody>
  );
}
