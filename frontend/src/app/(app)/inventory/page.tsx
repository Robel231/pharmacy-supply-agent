import type { Metadata } from "next";
import { Suspense } from "react";
import { PageBody, PageHeader } from "@/components/page";
import { LoadingBlock } from "@/components/states";
import { InventoryView } from "./inventory-view";

export const metadata: Metadata = { title: "Inventory" };

export default function InventoryPage() {
  return (
    <PageBody>
      <PageHeader
        title="Inventory"
        description="Every product at every branch, the likeliest stockout first. Select a line for its batches, open orders and demand forecast."
      />
      <Suspense fallback={<LoadingBlock height={480} />}>
        <InventoryView />
      </Suspense>
    </PageBody>
  );
}
