import { ArrowLeft } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";
import { buttonVariants } from "@/components/ui/button";

export const metadata: Metadata = { title: "Order" };

async function OrderTitle({ params }: { params: Promise<{ orderId: string }> }) {
  const { orderId } = await params;
  return <>Purchase order {decodeURIComponent(orderId)}</>;
}

export default function OrderPage({ params }: PageProps<"/orders/[orderId]">) {
  return (
    <PageBody>
      <Link href="/orders" className={buttonVariants({ variant: "ghost", size: "sm", className: "-ml-2" })}>
        <ArrowLeft /> Orders
      </Link>
      <PageHeader
        title={
          <Suspense fallback="Purchase order">
            <OrderTitle params={params} />
          </Suspense>
        }
        description="Lines ordered, confirmed and received; every state change; and the conversation with the supplier."
      />
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_400px]">
        <div className="space-y-5">
          <Panel flush title="Lines" description="Ordered, confirmed and received quantities with prices">
            <PendingEndpoint needs="orders" compact />
          </Panel>
          <Panel title="Email thread" description="Outbound from the agent; supplier replies are read as data only">
            <PendingEndpoint needs="orderMail" compact />
          </Panel>
        </div>
        <Panel title="Timeline" description="State transitions, follow-ups and timeouts">
          <PendingEndpoint needs="orders" compact />
        </Panel>
      </div>
    </PageBody>
  );
}
