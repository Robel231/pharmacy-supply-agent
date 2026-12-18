"use client";

import { Upload } from "lucide-react";
import { useState } from "react";
import { Panel } from "@/components/page";
import { InvoiceDropzone } from "@/components/receiving";
import { PendingEndpoint } from "@/components/states";
import { Button } from "@/components/ui/button";
import { hasOperation } from "@/lib/api/client";

const UPLOAD_OP = "POST /api/v1/receiving/invoices";

/**
 * Photo on the left, extracted lines and differences on the right. Choosing a photo
 * works now (local preview); sending it for extraction waits on the receiving API.
 */
export function ReceivingWorkspace() {
  const [file, setFile] = useState<File | null>(null);
  const canUpload = hasOperation(UPLOAD_OP);

  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Panel
        title="Invoice photo"
        description="Taken on a phone or scanned"
        footer={
          !canUpload && file ? "Extraction starts once the backend serves the receiving endpoint. The photo has not been sent anywhere." : undefined
        }
        actions={
          file && (
            <Button size="sm" disabled={!canUpload} title={canUpload ? undefined : "The receiving API is not available yet"}>
              <Upload /> Read invoice
            </Button>
          )
        }
      >
        <InvoiceDropzone file={file} onFile={setFile} />
      </Panel>
      <div className="space-y-5">
        <Panel flush title="Extracted lines" description="Product, quantity, lot, expiry and unit price, matched to the catalogue and the order">
          <PendingEndpoint needs="receiving" compact />
        </Panel>
        <Panel flush title="Differences" description="Short, substituted, overpriced or short-dated lines, each with a drafted claim">
          <PendingEndpoint needs="receiving" compact />
        </Panel>
      </div>
    </div>
  );
}
