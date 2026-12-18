import type { Metadata } from "next";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";

export const metadata: Metadata = { title: "Suppliers" };

export default function SuppliersPage() {
  return (
    <PageBody>
      <PageHeader
        title="Suppliers"
        description="Scorecards built from delivery history and quotes: on-time rate, fill rate, lead time and its spread, price against the median quote, response time and short-dated deliveries."
      />
      <Panel flush title="Scorecards" description="Each metric against the median across suppliers">
        <PendingEndpoint needs="suppliers" />
      </Panel>
      <Panel flush title="Recent requests for quotes" description="Quotes received, counter-offers and awards">
        <PendingEndpoint needs="quotes" compact />
      </Panel>
    </PageBody>
  );
}
