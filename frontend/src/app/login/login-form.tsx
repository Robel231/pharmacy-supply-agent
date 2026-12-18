"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, Loader2 } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api/client";
import { authApi } from "@/lib/auth/contract";
import { SESSION_KEY, useSession } from "@/lib/auth/session";

/** Only same-site paths, so `?next=` cannot send someone to another origin. */
function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

function loginMessage(err: unknown): string {
  if (!(err instanceof ApiError)) return "Something went wrong. Try again.";
  if (err.status === 401 || err.status === 400 || err.status === 422) return "Email or password is incorrect.";
  if (err.status === 404 || err.status === 405)
    return "Sign-in is not available on the backend yet (no /api/v1/auth/login route).";
  if (err.status === 429) return "Too many attempts. Wait a minute and try again.";
  if (err.isUnreachable) return "Can't reach the server. Check your connection and try again.";
  return err.message;
}

export function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const { status } = useSession();
  const next = safeNext(params.get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  // already signed in: go straight on
  useEffect(() => {
    if (status === "authenticated") router.replace(next);
  }, [status, next, router]);

  const login = useMutation({
    mutationFn: authApi.login,
    onSuccess: (user) => {
      qc.setQueryData(SESSION_KEY, user);
      router.replace(next);
    },
  });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    login.mutate({ email: email.trim(), password });
  };

  return (
    <form onSubmit={onSubmit} className="space-y-5" noValidate>
      <div className="space-y-2">
        <Label htmlFor="email">Email</Label>
        <Input
          id="email"
          type="email"
          autoComplete="username"
          inputMode="email"
          required
          autoFocus
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="h-10"
          aria-invalid={login.isError || undefined}
        />
      </div>
      <div className="space-y-2">
        <Label htmlFor="password">Password</Label>
        <Input
          id="password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="h-10"
          aria-invalid={login.isError || undefined}
        />
      </div>
      {login.isError && (
        <p role="alert" className="flex items-start gap-2 rounded-lg border border-critical/25 bg-critical/8 px-3 py-2 text-[13px] text-critical-ink">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          {loginMessage(login.error)}
        </p>
      )}
      <Button type="submit" size="lg" className="h-10 w-full" disabled={login.isPending || !email || !password}>
        {login.isPending && <Loader2 className="animate-spin" />}
        {login.isPending ? "Signing in…" : "Sign in"}
      </Button>
    </form>
  );
}
