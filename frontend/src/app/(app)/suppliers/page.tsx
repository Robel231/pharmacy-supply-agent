import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { SuppliersView } from "./supplier-views";

export const metadata: Metadata = { title: "Suppliers" };

export default function SuppliersPage() {
  return (
    <PageBody>
      <PageHeader
        title="Suppliers"
        description="Scorecards built from delivery history and quotes: on-time rate, fill rate, lead time and its spread, price against the median quote, reply time and short-dated deliveries."
      />
      <SuppliersView />
    </PageBody>
  );
}
