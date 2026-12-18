import Link from "next/link";
import { BrandMark } from "@/components/shell/brand";
import { buttonVariants } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-5 px-6 text-center">
      <BrandMark />
      <div className="space-y-1.5">
        <h1 className="text-lg font-semibold">Page not found</h1>
        <p className="text-sm text-muted-foreground">The link may be old, or the page moved.</p>
      </div>
      <Link href="/" className={buttonVariants({ variant: "outline" })}>
        Back to the dashboard
      </Link>
    </main>
  );
}
