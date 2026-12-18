import { ArrowLeft } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { PageBody } from "@/components/page";
import { LoadingBlock } from "@/components/states";
import { buttonVariants } from "@/components/ui/button";
import { OrderDetailView } from "./order-detail";

export const metadata: Metadata = { title: "Order" };

async function Detail({ params }: { params: Promise<{ orderId: string }> }) {
  const { orderId } = await params;
  return <OrderDetailView id={Number(orderId)} />;
}

export default function OrderPage({ params }: PageProps<"/orders/[orderId]">) {
  return (
    <PageBody>
      <Link href="/orders" className={buttonVariants({ variant: "ghost", size: "sm", className: "-ml-2" })}>
        <ArrowLeft /> Orders
      </Link>
      <Suspense fallback={<LoadingBlock height={320} />}>
        <Detail params={params} />
      </Suspense>
    </PageBody>
  );
}
