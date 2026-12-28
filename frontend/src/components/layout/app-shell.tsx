"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BrainCircuit,
  Building2,
  Check,
  ChevronDown,
  Cpu,
  LayoutDashboard,
  LogOut,
  MessageSquare,
  Settings,
  Shield,
  User as UserIcon,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { ProtectedRoute } from "@/components/auth/protected-route";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/chat", label: "AI Chat", icon: MessageSquare },
  { href: "/workspaces", label: "Workspaces", icon: Building2 },
  { href: "/settings/ai", label: "AI Models", icon: Cpu },
  { href: "/settings", label: "Account", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const {
    user,
    workspaces,
    activeWorkspace,
    activeSessionsCount,
    selectWorkspace,
    logout,
  } = useAuth();

  const [wsOpen, setWsOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const handleLogout = async () => {
    setLoggingOut(true);
    setProfileOpen(false);
    await logout();
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setWsOpen(false);
        setProfileOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  return (
    <ProtectedRoute>
      <div className="min-h-screen overflow-x-clip">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-xl focus:border focus:border-cyan-400/60 focus:bg-[#0A1020] focus:px-4 focus:py-2 focus:text-xs focus:font-semibold focus:text-cyan-200"
        >
          Skip to main content
        </a>
        <header className="sticky top-0 z-40 border-b border-white/10 bg-[#070B14]/80 backdrop-blur-xl">
          <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
            <div className="flex items-center gap-3 sm:gap-5">
              <Link
                href="/dashboard"
                className="flex items-center gap-2.5 rounded-lg text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
              >
                <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-violet-500 to-cyan-400 text-slate-950 shadow-lg shadow-violet-500/20">
                  <BrainCircuit className="h-5 w-5" aria-hidden="true" />
                </span>
                <span className="hidden font-heading text-[17px] font-semibold tracking-[-0.02em] sm:inline">
                  RepoMind
                </span>
              </Link>

              {/* Workspace Switcher */}
              <div className="relative">
                <button
                  type="button"
                  onClick={() => {
                    setWsOpen((prev) => !prev);
                    setProfileOpen(false);
                  }}
                  aria-expanded={wsOpen}
                  aria-haspopup="listbox"
                  className="flex items-center gap-2 rounded-xl border border-white/15 bg-white/[0.04] px-3 py-2 text-left text-xs text-slate-100 transition-colors hover:border-white/25 hover:bg-white/[0.08] cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
                >
                  <Building2 className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                  <span className="max-w-[140px] truncate font-medium sm:max-w-[180px]">
                    {activeWorkspace?.name ?? "Select Workspace"}
                  </span>
                  {activeWorkspace ? (
                    <span className="hidden rounded bg-violet-500/20 px-1.5 py-0.5 font-mono text-[10px] uppercase text-violet-200 sm:inline">
                      {activeWorkspace.role}
                    </span>
                  ) : null}
                  <ChevronDown className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                </button>

                {wsOpen ? (
                  <div
                    role="listbox"
                    aria-label="Switch active workspace"
                    className="absolute left-0 mt-2 w-72 rounded-2xl border border-white/15 bg-[#0D1528]/95 p-2 shadow-2xl backdrop-blur-xl"
                  >
                    <p className="px-3 py-1.5 font-mono text-[11px] font-medium tracking-[0.04em] text-slate-400">
                      Your Workspaces ({workspaces.length})
                    </p>
                    <div className="max-h-64 space-y-1 overflow-y-auto">
                      {workspaces.map((ws) => {
                        const isSelected = ws.id === activeWorkspace?.id;
                        return (
                          <button
                            key={ws.id}
                            type="button"
                            role="option"
                            aria-selected={isSelected}
                            onClick={() => {
                              selectWorkspace(ws.id);
                              setWsOpen(false);
                            }}
                            className={cn(
                              "flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-xs transition-colors cursor-pointer",
                              isSelected
                                ? "bg-violet-500/20 text-white"
                                : "text-slate-300 hover:bg-white/[0.06] hover:text-white"
                            )}
                          >
                            <div className="min-w-0">
                              <p className="truncate font-medium">{ws.name}</p>
                              <p className="text-[11px] text-slate-400">
                                {ws.is_personal ? "Personal" : "Team"} ·{" "}
                                {ws.role.toUpperCase()} · {ws.member_count} member
                                {ws.member_count === 1 ? "" : "s"}
                              </p>
                            </div>
                            {isSelected ? (
                              <Check className="h-4 w-4 shrink-0 text-cyan-300" aria-hidden="true" />
                            ) : null}
                          </button>
                        );
                      })}
                    </div>
                    <div className="mt-2 border-t border-white/10 pt-2">
                      <Link
                        href="/workspaces"
                        onClick={() => setWsOpen(false)}
                        className="flex w-full items-center justify-center gap-2 rounded-xl bg-white/[0.05] px-3 py-2 text-xs font-medium text-cyan-200 transition-colors hover:bg-white/[0.1]"
                      >
                        Manage or Create Workspaces
                      </Link>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>

            {/* Navigation */}
            <nav aria-label="Workspace navigation" className="hidden items-center gap-1 lg:flex">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const isActive = pathname === item.href;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={cn(
                      "inline-flex items-center gap-2 rounded-xl px-3.5 py-2 text-sm font-medium transition-colors",
                      isActive
                        ? "bg-white/[0.08] text-white"
                        : "text-slate-400 hover:bg-white/[0.04] hover:text-slate-100"
                    )}
                  >
                    <Icon className="h-4 w-4 text-cyan-300/80" aria-hidden="true" />
                    {item.label}
                  </Link>
                );
              })}
            </nav>

            {/* Profile Menu */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setProfileOpen((prev) => !prev);
                  setWsOpen(false);
                }}
                aria-expanded={profileOpen}
                className="flex items-center gap-2.5 rounded-xl border border-white/15 bg-white/[0.04] px-3 py-1.5 text-left transition-colors hover:border-white/25 hover:bg-white/[0.08] cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
              >
                <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-violet-500/30 to-cyan-500/30 text-cyan-200">
                  <UserIcon className="h-4 w-4" aria-hidden="true" />
                </span>
                <span className="hidden max-w-[120px] truncate text-xs font-medium text-slate-100 sm:inline">
                  {user?.full_name}
                </span>
                <ChevronDown className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
              </button>

              {profileOpen ? (
                <div className="absolute right-0 mt-2 w-64 rounded-2xl border border-white/15 bg-[#0D1528]/95 p-2 shadow-2xl backdrop-blur-xl">
                  <div className="border-b border-white/10 px-3 py-2.5">
                    <p className="truncate text-sm font-semibold text-white">
                      {user?.full_name}
                    </p>
                    <p className="truncate text-xs text-slate-400">{user?.email}</p>
                    <div className="mt-2">
                      <Badge tone="cyan">
                        {activeSessionsCount} active session
                        {activeSessionsCount === 1 ? "" : "s"}
                      </Badge>
                    </div>
                  </div>
                  <div className="mt-1 space-y-1">
                    <Link
                      href="/settings"
                      onClick={() => setProfileOpen(false)}
                      className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs text-slate-200 hover:bg-white/[0.07]"
                    >
                      <Settings className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                      Account Settings
                    </Link>
                    <Link
                      href="/settings/security"
                      onClick={() => setProfileOpen(false)}
                      className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs text-slate-200 hover:bg-white/[0.07]"
                    >
                      <Shield className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                      Security &amp; Sessions
                    </Link>
                    <Link
                      href="/workspaces"
                      onClick={() => setProfileOpen(false)}
                      className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs text-slate-200 hover:bg-white/[0.07] md:hidden"
                    >
                      <Building2 className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                      Workspaces
                    </Link>
                    <button
                      type="button"
                      onClick={() => void handleLogout()}
                      disabled={loggingOut}
                      className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-xs text-rose-300 hover:bg-rose-500/15 cursor-pointer disabled:opacity-50"
                    >
                      <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                      {loggingOut ? "Signing out..." : "Sign Out"}
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
          {/* Mobile & Tablet Primary Navigation Strip */}
          <nav
            aria-label="Mobile workspace navigation"
            className="flex items-center gap-1 overflow-x-auto border-t border-white/10 px-3 py-2 lg:hidden"
          >
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isActive = pathname === item.href;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition-colors",
                    isActive
                      ? "bg-white/[0.1] text-white"
                      : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-100"
                  )}
                >
                  <Icon className="h-3.5 w-3.5 text-cyan-300/80" aria-hidden="true" />
                  {item.label}
                </Link>
              );
            })}
          </nav>
        </header>

        <main id="main-content" className="relative z-10 mx-auto max-w-6xl px-4 py-8 sm:px-6">
          {children}
        </main>
      </div>
    </ProtectedRoute>
  );
}
