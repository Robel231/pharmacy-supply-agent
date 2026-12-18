import type { Metadata } from "next";
import { Suspense } from "react";
import { BrandMark } from "@/components/shell/brand";
import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Sign in" };

export default function LoginPage() {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[1fr_minmax(0,560px)]">
      <aside className="relative hidden overflow-hidden border-r bg-sidebar lg:flex lg:flex-col lg:justify-between lg:p-10">
        <div className="flex items-center gap-2.5">
          <BrandMark />
          <span className="text-sm font-semibold">Pharmacy Supply Agent</span>
        </div>
        <div className="max-w-md space-y-6">
          <p className="text-2xl leading-snug font-semibold tracking-tight text-balance">
            Buy what the branches will sell, with the cash you have, from the suppliers who deliver.
          </p>
          <ul className="space-y-3 text-sm text-muted-foreground">
            <li className="flex gap-3">
              <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
              Forecasts per product and branch, with holidays, fasting and weather.
            </li>
            <li className="flex gap-3">
              <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
              An optimised buying plan under the weekly budget, transfers before purchases.
            </li>
            <li className="flex gap-3">
              <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
              Every action checked by policy, every decision in the audit log.
            </li>
          </ul>
        </div>
        <p className="text-xs text-muted-foreground">Procurement and inventory for multi-branch pharmacies</p>
      </aside>

      <main className="flex items-center justify-center px-5 py-10 sm:px-10">
        <div className="w-full max-w-sm space-y-8">
          <div className="space-y-2">
            <BrandMark className="lg:hidden" />
            <h1 className="text-xl font-semibold tracking-tight">Sign in</h1>
            <p className="text-sm text-muted-foreground">Use the email and password your pharmacy owner set up.</p>
          </div>
          <Suspense>
            <LoginForm />
          </Suspense>
        </div>
      </main>
    </div>
  );
}
