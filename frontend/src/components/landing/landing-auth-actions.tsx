"use client";

import Link from "next/link";
import { ArrowRight, LayoutDashboard, LogIn } from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";

export function LandingAuthActions() {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <div className="h-9 w-28 animate-pulse rounded-xl bg-white/[0.06]" />
    );
  }

  if (user) {
    return (
      <Link
        href="/dashboard"
        className="inline-flex h-9 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-cyan-500 px-4 text-xs font-semibold text-slate-950 shadow-lg shadow-violet-500/20 transition-all hover:brightness-110"
      >
        <LayoutDashboard className="h-3.5 w-3.5" aria-hidden="true" />
        Open Dashboard
      </Link>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <Link
        href="/login"
        className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.04] px-3.5 text-xs font-medium text-slate-200 transition-colors hover:bg-white/[0.09] hover:text-white"
      >
        <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
        Sign In
      </Link>
      <Link
        href="/register"
        className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-gradient-to-r from-violet-500 to-cyan-500 px-3.5 text-xs font-semibold text-slate-950 shadow-lg shadow-violet-500/20 transition-all hover:brightness-110"
      >
        Get Started
        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
      </Link>
    </div>
  );
}
