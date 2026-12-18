import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { AuditView } from "./audit-view";

export const metadata: Metadata = { title: "Audit log" };

export default function AuditPage() {
  return (
    <PageBody>
      <PageHeader
        title="Audit log"
        description="Every action the agent proposed or took: what it saw, its reasoning, the tools it called, the policy decision, who approved, and the tokens it cost."
      />
      <AuditView />
    </PageBody>
  );
}
