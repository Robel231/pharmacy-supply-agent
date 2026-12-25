import type { Metadata } from "next";
import { Suspense } from "react";
import { PageBody } from "@/components/page";
import { LoadingBlock } from "@/components/states";
import { BackToInventory, ProductView } from "../../product-view";

export const metadata: Metadata = { title: "Product stock" };

async function Detail({ params }: { params: Promise<{ productId: string; branchId: string }> }) {
  const { productId, branchId } = await params;
  return <ProductView productId={Number(productId)} branchId={Number(branchId)} />;
}

export default function ProductStockPage({ params }: PageProps<"/inventory/[productId]/[branchId]">) {
  return (
    <PageBody>
      <BackToInventory />
      <Suspense fallback={<LoadingBlock height={480} />}>
        <Detail params={params} />
      </Suspense>
    </PageBody>
  );
}
