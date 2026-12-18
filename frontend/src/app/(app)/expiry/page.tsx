import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { ExpiryView } from "./expiry-view";

export const metadata: Metadata = { title: "Expiry & recalls" };

export default function ExpiryPage() {
  return (
    <PageBody>
      <PageHeader
        title="Expiry & recalls"
        description="Batches unlikely to sell before they expire, with the best action for each (transfer, return within the supplier's window, discount, write off), and recall notices matched by ingredient and lot."
      />
      <ExpiryView />
    </PageBody>
  );
}
