import Link from "next/link";
import { PageBody, PageHeader } from "@/components/page";
import { Today } from "@/components/today";
import { buttonVariants } from "@/components/ui/button";
import { DashboardView } from "./dashboard-view";

export default function DashboardPage() {
  return (
    <PageBody>
      <PageHeader
        title="Dashboard"
        description={
          <>
            <Today /> · Addis Ababa
          </>
        }
        actions={
          <Link href="/plan" className={buttonVariants({ variant: "outline" })}>
            Open buying plan
          </Link>
        }
      />
      <DashboardView />
    </PageBody>
  );
}
