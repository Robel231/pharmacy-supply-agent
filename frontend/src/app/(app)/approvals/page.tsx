import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { ApprovalsView } from "./approvals-view";

export const metadata: Metadata = { title: "Approvals" };

export default function ApprovalsPage() {
  return (
    <PageBody className="max-w-4xl">
      <PageHeader
        title="Approvals"
        description="Actions the policy engine held for a decision. Open “Why” for the agent's reasoning, the policy rules that held it, and the message it would send."
      />
      <ApprovalsView />
    </PageBody>
  );
}
