import type { Metadata } from "next";
import { PageBody, PageHeader } from "@/components/page";
import { SettingsForm } from "./settings-form";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <PageBody className="max-w-5xl">
      <PageHeader
        title="Settings"
        description="The limits the policy engine enforces. Changes apply to the next plan and are written to the audit log."
      />
      <SettingsForm />
    </PageBody>
  );
}
