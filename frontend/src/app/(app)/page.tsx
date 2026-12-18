import { AlertTriangle, CircleDollarSign, Hourglass, PiggyBank } from "lucide-react";
import Link from "next/link";
import { KpiCard, KpiGrid } from "@/components/kpi-card";
import { PageBody, PageHeader, Panel } from "@/components/page";
import { PendingEndpoint } from "@/components/states";
import { Today } from "@/components/today";
import { buttonVariants } from "@/components/ui/button";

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

      <KpiGrid>
        <KpiCard label="Saved this month" value={null} icon={PiggyBank} hint="vs habit-based ordering" />
        <KpiCard label="Stockout risk, A items" value={null} icon={AlertTriangle} hint="next 7 days" />
        <KpiCard label="Awaiting approval" value={null} icon={Hourglass} hint="actions held by policy" />
        <KpiCard label="Budget committed" value={null} icon={CircleDollarSign} hint="this week" />
      </KpiGrid>

      <div className="grid gap-5 xl:grid-cols-3">
        <div className="space-y-5 xl:col-span-2">
          <Panel title="Risk by branch" description="Stock value by risk class at each branch">
            <PendingEndpoint needs="dashboard" compact />
          </Panel>
          <Panel
            title="Awaiting your approval"
            description="Actions the policy engine held, highest value first"
            actions={
              <Link href="/approvals" className={buttonVariants({ variant: "ghost", size: "sm" })}>
                View all
              </Link>
            }
          >
            <PendingEndpoint needs="actions" compact />
          </Panel>
        </div>
        <div className="space-y-5">
          <Panel title="Cash plan this week" description="What the plan needs against the budget">
            <PendingEndpoint needs="plan" compact />
          </Panel>
          <Panel title="Alerts" description="Recalls, late orders, expiring stock">
            <PendingEndpoint needs="alerts" compact />
          </Panel>
        </div>
      </div>
    </PageBody>
  );
}
