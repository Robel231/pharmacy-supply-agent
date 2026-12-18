"use client";

import { MoreHorizontal } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense, useState } from "react";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { isActive, MOBILE_PRIMARY, NAV_ITEMS } from "@/lib/nav";
import { cn } from "@/lib/utils";
import { ApiStatus } from "./api-status";
import { useVisibleNav } from "./sidebar-nav";

/** Phone navigation: four tabs at the bottom, and "More" opens every page in a sheet. */
export function MobileTabBar() {
  // the pathname is request data on dynamic routes: the highlight streams in behind Suspense
  return (
    <Suspense fallback={<TabBar pathname={null} />}>
      <TabBarWithPath />
    </Suspense>
  );
}

function TabBarWithPath() {
  return <TabBar pathname={usePathname()} />;
}

function TabBar({ pathname }: { pathname: string | null }) {
  const groups = useVisibleNav();
  const [open, setOpen] = useState(false);
  const primary = MOBILE_PRIMARY.map((href) => NAV_ITEMS.find((i) => i.href === href)!);
  const on = (href: string) => pathname !== null && isActive(href, pathname);
  const moreActive = pathname !== null && !primary.some((i) => on(i.href));

  const tab = "flex flex-1 flex-col items-center justify-center gap-0.5 pt-1.5 pb-1 text-[10.5px] font-medium";
  return (
    <>
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-40 border-t bg-background/95 pb-safe backdrop-blur supports-[backdrop-filter]:bg-background/80 lg:hidden"
      >
        <div className="flex h-14">
          {primary.map((item) => {
            const active = on(item.href);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={cn(tab, active ? "text-primary" : "text-muted-foreground")}
              >
                <Icon aria-hidden className="size-5" strokeWidth={active ? 2.25 : 1.75} />
                {item.label === "Buying plan" ? "Plan" : item.label}
              </Link>
            );
          })}
          <button
            type="button"
            onClick={() => setOpen(true)}
            aria-haspopup="dialog"
            className={cn(tab, moreActive ? "text-primary" : "text-muted-foreground")}
          >
            <MoreHorizontal aria-hidden className="size-5" />
            More
          </button>
        </div>
      </nav>

      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="bottom" className="max-h-[85dvh] gap-0 rounded-t-2xl p-0 pb-safe">
          <SheetHeader className="border-b px-4 py-3">
            <SheetTitle>All pages</SheetTitle>
            <SheetDescription className="sr-only">Every section of the app</SheetDescription>
          </SheetHeader>
          <div className="overflow-y-auto px-2 py-2">
            {groups.map((g) => (
              <div key={g.label} className="py-1.5">
                <p className="px-3 pb-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">{g.label}</p>
                {g.items.map((item) => {
                  const Icon = item.icon;
                  const active = on(item.href);
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      onClick={() => setOpen(false)}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "flex items-center gap-3 rounded-lg px-3 py-2.5",
                        active ? "bg-accent" : "active:bg-accent",
                      )}
                    >
                      <Icon aria-hidden className={cn("size-[18px] shrink-0", active ? "text-primary" : "text-muted-foreground")} />
                      <span className="min-w-0">
                        <span className="block text-sm font-medium">{item.label}</span>
                        <span className="block truncate text-xs text-muted-foreground">{item.description}</span>
                      </span>
                    </Link>
                  );
                })}
              </div>
            ))}
          </div>
          <div className="border-t px-4 py-3">
            <ApiStatus />
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
