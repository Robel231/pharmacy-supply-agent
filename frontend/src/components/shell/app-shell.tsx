"use client";

import { CloudOff, KeyRound, RotateCw } from "lucide-react";
import { Suspense, useMemo, type ReactNode } from "react";
import { useBranchesFromPlan } from "@/lib/api/queries";
import { Button } from "@/components/ui/button";
import { useRequireSession, useSession } from "@/lib/auth/session";
import { BranchProvider, type Branch } from "@/lib/branch";
import { ApiStatus } from "./api-status";
import { Brand } from "./brand";
import { BranchSwitcher } from "./branch-switcher";
import { MobileTabBar } from "./mobile-nav";
import { SidebarNav } from "./sidebar-nav";
import { UserMenu } from "./user-menu";

const NO_BRANCHES: Branch[] = [];

/** Sends anonymous visitors to /login. Reads the pathname, so it sits behind Suspense. */
function AnonymousRedirect() {
  useRequireSession();
  return null;
}

function SessionBanner() {
  const { status, refresh } = useSession();
  if (status === "auth-unavailable") {
    return (
      <div className="flex items-start gap-2.5 border-b border-info/20 bg-info/8 px-4 py-2.5 text-xs text-info-ink sm:items-center lg:px-8">
        <KeyRound aria-hidden className="mt-px size-3.5 shrink-0 sm:mt-0" />
        <p className="leading-relaxed">
          <span className="font-medium">Sign-in is not live yet.</span> The backend has no auth routes, so you are seeing
          the app without a session. Sections stay empty until their API lands; nothing here is sample data.
        </p>
      </div>
    );
  }
  if (status === "unreachable") {
    return (
      <div className="flex items-center gap-2.5 border-b border-critical/20 bg-critical/8 px-4 py-2 text-xs text-critical-ink lg:px-8">
        <CloudOff aria-hidden className="size-3.5 shrink-0" />
        <p className="flex-1">
          <span className="font-medium">Can&apos;t reach the API.</span> Check that the backend is running.
        </p>
        <Button size="xs" variant="outline" onClick={() => void refresh()}>
          <RotateCw /> Retry
        </Button>
      </div>
    );
  }
  return null;
}

/**
 * The signed-in frame: a fixed sidebar from `lg`, a top bar with the branch switcher
 * and account menu, and a bottom tab bar on phones.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const { status, user } = useSession();
  const fromPlan = useBranchesFromPlan(status === "authenticated");
  const branches = useMemo(() => {
    if (fromPlan.length) return fromPlan;
    // staff: at least their own branch, from the session
    return user?.branch_id != null && user.branch_name ? [{ id: user.branch_id, name: user.branch_name }] : NO_BRANCHES;
  }, [fromPlan, user]);

  return (
    <BranchProvider branches={branches}>
      <Suspense>
        <AnonymousRedirect />
      </Suspense>
      <div className="flex min-h-dvh">
        {/* The column stretches with the page (background and border run full height);
            the nav inside sticks to the viewport. */}
        <aside className="z-30 hidden w-60 shrink-0 border-r bg-sidebar lg:block">
          <div className="sticky top-0 flex h-dvh flex-col">
            <div className="flex h-14 items-center px-4">
              <Brand />
            </div>
            <div className="flex-1 overflow-y-auto px-2.5 py-3 scrollbar-thin">
              <SidebarNav />
            </div>
            <div className="border-t px-4 py-3">
              <ApiStatus />
            </div>
          </div>
        </aside>

        <div className="flex min-h-dvh min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-20 flex h-14 items-center gap-2 border-b bg-background/90 px-4 backdrop-blur supports-[backdrop-filter]:bg-background/75 sm:px-6 lg:px-8">
            <Brand compact className="lg:hidden" />
            <BranchSwitcher className="ml-1 lg:ml-0" />
            <div className="ml-auto flex items-center gap-2">
              <UserMenu />
            </div>
          </header>
          <SessionBanner />
          {/* Always render the page: it is a static shell that owns its own data states.
              Dropping it while the session loads would break instant navigation. */}
          <main
            id="main"
            aria-busy={status === "loading" || undefined}
            className="flex-1 pb-[calc(3.5rem+env(safe-area-inset-bottom))] lg:pb-0"
          >
            {children}
          </main>
        </div>
        <MobileTabBar />
      </div>
    </BranchProvider>
  );
}
