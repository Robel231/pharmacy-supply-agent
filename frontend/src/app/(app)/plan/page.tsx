import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { PlanView } from "./plan-view";

export const metadata: Metadata = { title: "Buying plan" };

export default function PlanPage() {
  return (
    <PageBody>
      <PageHeader
        title="Buying plan"
        description="The optimiser's order for this week: which lines to buy, how much and from whom, under the cash budget. Transfers between branches come first."
      />
      <PlanView />
    </PageBody>
  );
}
