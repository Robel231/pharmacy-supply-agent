import { ArrowLeft } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { PageBody } from "@/components/page";
import { LoadingBlock } from "@/components/states";
import { buttonVariants } from "@/components/ui/button";
import { SupplierDetailView } from "../supplier-views";

export const metadata: Metadata = { title: "Supplier" };

async function Detail({ params }: { params: Promise<{ supplierId: string }> }) {
  const { supplierId } = await params;
  return <SupplierDetailView id={Number(supplierId)} />;
}

export default function SupplierPage({ params }: PageProps<"/suppliers/[supplierId]">) {
  return (
    <PageBody>
      <Link href="/suppliers" className={buttonVariants({ variant: "ghost", size: "sm", className: "-ml-2" })}>
        <ArrowLeft /> Suppliers
      </Link>
      <Suspense fallback={<LoadingBlock height={320} />}>
        <Detail params={params} />
      </Suspense>
    </PageBody>
  );
}
