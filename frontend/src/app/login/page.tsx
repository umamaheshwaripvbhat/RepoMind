"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { motion } from "framer-motion";
import {
  AlertCircle,
  ArrowRight,
  BrainCircuit,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  ShieldCheck,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GlassCard } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ApiClientError, loginUser, requestPasswordReset } from "@/lib/api";

function LoginFormContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { setSessionFromAuth } = useAuth();

  const sessionExpired = searchParams.get("expired") === "1";
  const nextPath = searchParams.get("next") || "/dashboard";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [rememberMe, setRememberMe] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [showForgotPanel, setShowForgotPanel] = useState(false);
  const [forgotEmail, setForgotEmail] = useState("");
  const [forgotSubmitting, setForgotSubmitting] = useState(false);
  const [forgotFeedback, setForgotFeedback] = useState<string | null>(null);
  const [forgotError, setForgotError] = useState<string | null>(null);

  const handleLogin = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setErrorMessage(null);

    if (!email.includes("@") || password.length === 0) {
      setErrorMessage("Please enter both your email address and password.");
      return;
    }

    setSubmitting(true);
    try {
      const result = await loginUser({
        email: email.trim(),
        password,
        remember_me: rememberMe,
      });
      setSessionFromAuth(result);
      const safeTarget = nextPath.startsWith("/") ? nextPath : "/dashboard";
      router.push(safeTarget);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage("Unable to reach the authentication server.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleForgotSubmit = async (
    event: React.FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    setForgotError(null);
    setForgotFeedback(null);

    if (!forgotEmail.includes("@")) {
      setForgotError("Please enter a valid email address.");
      return;
    }

    setForgotSubmitting(true);
    try {
      const res = await requestPasswordReset(forgotEmail.trim());
      setForgotFeedback(res.message);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setForgotError(err.message);
      } else {
        setForgotError("Unable to submit password reset request.");
      }
    } finally {
      setForgotSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center px-4 py-12">
      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.22 }}
        className="w-full max-w-md space-y-6"
      >
        <div className="text-center">
          <Link
            href="/"
            className="inline-flex items-center gap-2.5 rounded-xl text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
          >
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-violet-500 to-cyan-400 text-slate-950 shadow-lg shadow-violet-500/20">
              <BrainCircuit className="h-5 w-5" aria-hidden="true" />
            </span>
            <span className="font-heading text-lg font-semibold tracking-[-0.02em]">
              RepoMind
            </span>
          </Link>
          <h1 className="mt-5 font-heading text-2xl font-semibold tracking-[-0.02em] text-white sm:text-[28px]">
            Welcome back
          </h1>
          <p className="mt-2 text-sm text-slate-400">
            Sign in to access your workspaces and codebase intelligence tools.
          </p>
        </div>

        <GlassCard className="p-6 sm:p-8">
          {sessionExpired ? (
            <div
              role="status"
              className="mb-4 flex items-start gap-2.5 rounded-xl border border-amber-400/30 bg-amber-500/10 p-3.5 text-xs leading-relaxed text-amber-200"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>Your session expired. Please sign in again to continue.</span>
            </div>
          ) : null}

          <form onSubmit={handleLogin} noValidate className="space-y-4">
            {errorMessage ? (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-xl border border-rose-400/30 bg-rose-500/10 p-3.5 text-xs leading-relaxed text-rose-200"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{errorMessage}</span>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <label
                htmlFor="login-email"
                className="block text-xs font-medium text-slate-300"
              >
                Email Address
              </label>
              <Input
                id="login-email"
                name="email"
                type="email"
                autoComplete="email"
                placeholder="ada@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={submitting}
                required
              />
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label
                  htmlFor="login-password"
                  className="block text-xs font-medium text-slate-300"
                >
                  Password
                </label>
                <button
                  type="button"
                  onClick={() => {
                    setShowForgotPanel((prev) => !prev);
                    setForgotEmail(email);
                  }}
                  className="text-xs font-medium text-cyan-300 hover:text-cyan-200 cursor-pointer"
                >
                  Forgot password?
                </button>
              </div>
              <div className="relative">
                <Input
                  id="login-password"
                  name="password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  placeholder="Enter your password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  disabled={submitting}
                  className="pr-11"
                  required
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-200 cursor-pointer"
                >
                  {showPassword ? (
                    <EyeOff className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    <Eye className="h-4 w-4" aria-hidden="true" />
                  )}
                </button>
              </div>
            </div>

            <label className="flex items-center gap-2.5 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={rememberMe}
                onChange={(e) => setRememberMe(e.target.checked)}
                disabled={submitting}
                className="h-4 w-4 rounded border-white/20 bg-[#070B14] accent-cyan-400"
              />
              <span>Remember this session for 14 days (rotating HttpOnly cookie)</span>
            </label>

            <Button
              type="submit"
              variant="primary"
              size="lg"
              disabled={submitting}
              className="w-full"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  Signing in...
                </>
              ) : (
                <>
                  Sign In
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </>
              )}
            </Button>
          </form>

          {showForgotPanel ? (
            <form
              onSubmit={handleForgotSubmit}
              className="mt-5 space-y-3 rounded-xl border border-cyan-400/20 bg-cyan-500/[0.05] p-4"
            >
              <div className="flex items-center gap-2 text-xs font-semibold text-cyan-200">
                <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                Password Recovery Request
              </div>
              <p className="text-[11px] leading-relaxed text-slate-300">
                Enter your account email to record a non-enumerating password
                reset request.
              </p>
              {forgotError ? (
                <p role="alert" className="text-xs text-rose-300">
                  {forgotError}
                </p>
              ) : null}
              {forgotFeedback ? (
                <div
                  role="status"
                  className="flex items-start gap-2 text-xs text-emerald-200"
                >
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{forgotFeedback}</span>
                </div>
              ) : null}
              <div className="flex gap-2">
                <Input
                  type="email"
                  placeholder="ada@example.com"
                  value={forgotEmail}
                  onChange={(e) => setForgotEmail(e.target.value)}
                  disabled={forgotSubmitting}
                  className="h-9 text-xs"
                />
                <Button
                  type="submit"
                  variant="glass"
                  size="sm"
                  disabled={forgotSubmitting}
                >
                  {forgotSubmitting ? "Sending..." : "Request"}
                </Button>
              </div>
            </form>
          ) : null}

          <div className="mt-5 flex items-center justify-between border-t border-white/10 pt-5 text-xs text-slate-400">
            <span>New to RepoMind?</span>
            <Link
              href="/register"
              className="font-medium text-cyan-300 hover:text-cyan-200"
            >
              Create an account
            </Link>
          </div>
        </GlassCard>

        <div className="flex justify-center">
          <Badge tone="neutral">
            <ShieldCheck className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
            Protected with CSRF &amp; Refresh-Token Reuse Detection
          </Badge>
        </div>
      </motion.div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center text-sm text-slate-400">
          Loading sign-in...
        </div>
      }
    >
      <LoginFormContent />
    </Suspense>
  );
}
