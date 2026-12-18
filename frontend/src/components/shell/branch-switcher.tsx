"use client";

import { Check, ChevronsUpDown, Lock, MapPin } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useBranch } from "@/lib/branch";
import { cn } from "@/lib/utils";

/** Scope every page to one branch or all three. Staff are fixed to their own branch. */
export function BranchSwitcher({ className }: { className?: string }) {
  const { branches, scope, setScope, locked, current } = useBranch();
  const label = current?.name ?? (scope === "all" ? "All branches" : "Your branch");

  if (locked) {
    return (
      <div className={cn("flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[13px] font-medium", className)}>
        <MapPin aria-hidden className="size-3.5 text-muted-foreground" />
        <span className="truncate">{label}</span>
        <Lock aria-label="Fixed to your branch" className="size-3 text-muted-foreground" />
      </div>
    );
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={<Button variant="outline" size="default" className={cn("max-w-52 justify-between gap-1.5", className)} />}
      >
        <MapPin aria-hidden className="text-muted-foreground" />
        <span className="truncate">{label}</span>
        <ChevronsUpDown aria-hidden className="text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-60">
        <DropdownMenuGroup>
          <DropdownMenuLabel>Branch</DropdownMenuLabel>
          <DropdownMenuItem onClick={() => setScope("all")}>
            <span className="flex-1">All branches</span>
            {scope === "all" && <Check aria-hidden />}
          </DropdownMenuItem>
          {branches.map((b) => (
            <DropdownMenuItem key={b.id} onClick={() => setScope(b.id)}>
              <span className="flex-1 truncate">{b.name}</span>
              {scope === b.id && <Check aria-hidden />}
            </DropdownMenuItem>
          ))}
        </DropdownMenuGroup>
        {branches.length === 0 && (
          <>
            <DropdownMenuSeparator />
            <p className="px-2 py-1.5 text-xs leading-relaxed text-muted-foreground">
              Branch names load from the API once it serves the branch list.
            </p>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
