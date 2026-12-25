import type { Metadata } from "next";
import "@fontsource-variable/inter";
import "@fontsource-variable/jetbrains-mono";
import "@fontsource-variable/space-grotesk";
import { MotionConfig } from "framer-motion";
import { AuthProvider } from "@/components/auth/auth-provider";
import "./globals.css";

export const metadata: Metadata = {
  title: "RepoMind — AI-Powered Codebase Intelligence Platform",
  description:
    "Understand repositories with AST-aware chunking, pgvector + bm25s hybrid retrieval, cross-encoder reranking, NetworkX dependency graphs, and cited AI chat.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="selection:bg-violet-500/30 selection:text-white">
        <MotionConfig reducedMotion="user">
          <AuthProvider>{children}</AuthProvider>
        </MotionConfig>
      </body>
    </html>
  );
}
