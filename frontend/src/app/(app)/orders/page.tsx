import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { OrdersBoard } from "./orders-board";

export const metadata: Metadata = { title: "Orders" };

export default function OrdersPage() {
  return (
    <PageBody className="max-w-none">
      <PageHeader
        title="Orders"
        description="Every purchase order by state, from draft to matched. Open one for its lines, event timeline and supplier email thread."
      />
      <OrdersBoard />
    </PageBody>
  );
}
