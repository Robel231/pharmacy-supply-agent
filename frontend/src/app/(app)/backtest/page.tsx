import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { BacktestView } from "./backtest-view";

export const metadata: Metadata = { title: "Backtest" };

export default function BacktestPage() {
  return (
    <PageBody>
      <PageHeader
        title="Backtest"
        description="The last 90 days replayed day by day on the same demand: the agent's policy against a pharmacist ordering by habit (fixed min/max, one preferred supplier). Change the service level or budget, or turn transfers off, to re-run."
      />
      <BacktestView />
    </PageBody>
  );
}
