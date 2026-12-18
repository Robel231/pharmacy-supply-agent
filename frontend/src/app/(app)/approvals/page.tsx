import type { Metadata } from "next";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";

export const metadata: Metadata = { title: "Approvals" };

export default function ApprovalsPage() {
  return (
    <PageBody className="max-w-4xl">
      <PageHeader
        title="Approvals"
        description="Actions the policy engine held for a decision: orders, quotes, counter-offers, transfers, claims and write-offs. Each card says why the agent wants it and why policy held it."
      />
      <Panel flush>
        <PendingEndpoint needs="actions">
          Pending actions appear here as cards with approve and reject, once the backend serves{" "}
          <span className="text-foreground">actions and approvals</span>.
        </PendingEndpoint>
      </Panel>
    </PageBody>
  );
}
