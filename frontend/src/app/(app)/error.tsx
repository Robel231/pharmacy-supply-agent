"use client";

import { PageBody } from "@/components/page";
import { ErrorState } from "@/components/states";

export default function AppError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <PageBody>
      <div className="rounded-xl border bg-card">
        <ErrorState error={error} onRetry={reset} />
      </div>
    </PageBody>
  );
}
