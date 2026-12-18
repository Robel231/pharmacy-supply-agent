"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useSession } from "@/lib/auth/session";
import { isActive, NAV, type NavGroup } from "@/lib/nav";
import { cn } from "@/lib/utils";

/** Nav groups visible to the current user (owner-only pages are hidden from staff). */
export function useVisibleNav(): NavGroup[] {
  const { user } = useSession();
  const staff = user?.role === "branch_staff";
  return NAV.map((g) => ({ ...g, items: g.items.filter((i) => !(staff && i.ownerOnly)) })).filter((g) => g.items.length);
}

export function SidebarNav({ onNavigate, className }: { onNavigate?: () => void; className?: string }) {
  const pathname = usePathname();
  const groups = useVisibleNav();
  return (
    <nav aria-label="Main" className={cn("space-y-5", className)}>
      {groups.map((g) => (
        <div key={g.label} className="space-y-0.5">
          <p className="px-2.5 pb-1 text-[11px] font-medium tracking-wide text-muted-foreground/80 uppercase">{g.label}</p>
          {g.items.map((item) => {
            const active = isActive(item.href, pathname);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={onNavigate}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "group flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[13px] font-medium transition-colors outline-none focus-visible:ring-2 focus-visible:ring-sidebar-ring",
                  active
                    ? "bg-sidebar-accent text-sidebar-accent-foreground"
                    : "text-sidebar-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
                )}
              >
                <Icon
                  aria-hidden
                  className={cn("size-4 shrink-0", active ? "text-primary" : "text-muted-foreground group-hover:text-foreground")}
                />
                <span className="truncate">{item.label}</span>
              </Link>
            );
          })}
        </div>
      ))}
    </nav>
  );
}
