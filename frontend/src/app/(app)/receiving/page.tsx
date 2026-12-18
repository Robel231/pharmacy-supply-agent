import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { ReceivingWorkspace } from "./receiving-workspace";

export const metadata: Metadata = { title: "Receiving" };

export default function ReceivingPage() {
  return (
    <PageBody>
      <PageHeader
        title="Receiving"
        description="Photograph the delivery invoice. Gemini reads every line; the three-way match checks it against the order and the supplier's confirmation, and drafts claims for the differences."
      />
      <ReceivingWorkspace />
    </PageBody>
  );
}
