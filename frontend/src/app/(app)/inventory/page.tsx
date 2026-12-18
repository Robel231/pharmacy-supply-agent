import type { Metadata } from "next";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";

export const metadata: Metadata = { title: "Inventory" };

export default function InventoryPage() {
  return (
    <PageBody>
      <PageHeader
        title="Inventory"
        description="Stock per product and branch, with ABC/XYZ class, days of cover, reorder point and batches. Pick a product to see its forecast."
      />
      <Panel
        title="Demand forecast"
        description="Daily sales, the forecast with its range, and the holidays, fasting periods and weather behind it"
      >
        <PendingEndpoint needs="forecast" compact />
      </Panel>
      <Panel flush title="Products" description="Sorted by stockout risk; filter by name, class or category">
        <PendingEndpoint needs="inventory" />
      </Panel>
    </PageBody>
  );
}
