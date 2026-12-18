import { ArrowLeft } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";
import { buttonVariants } from "@/components/ui/button";

export const metadata: Metadata = { title: "Supplier" };

export default function SupplierPage() {
  return (
    <PageBody>
      <Link href="/suppliers" className={buttonVariants({ variant: "ghost", size: "sm", className: "-ml-2" })}>
        <ArrowLeft /> Suppliers
      </Link>
      <PageHeader title="Supplier" description="Scorecard, quoted prices against the market median, and negotiation history." />
      <div className="grid gap-5 xl:grid-cols-[360px_minmax(0,1fr)]">
        <Panel title="Scorecard">
          <PendingEndpoint needs="suppliers" compact />
        </Panel>
        <Panel title="Quoted price against the median" description="Per pack, for the lines this supplier carries">
          <PendingEndpoint needs="quotes" compact />
        </Panel>
      </div>
      <Panel flush title="Quote history" description="Requests, quotes, counter-offers and awards">
        <PendingEndpoint needs="quotes" compact />
      </Panel>
    </PageBody>
  );
}
