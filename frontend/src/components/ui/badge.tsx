import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium tracking-wide",
  {
    variants: {
      tone: {
        neutral: "border-white/15 bg-white/[0.05] text-slate-200",
        violet: "border-violet-400/30 bg-violet-500/15 text-violet-200",
        cyan: "border-cyan-400/30 bg-cyan-500/15 text-cyan-200",
        emerald: "border-emerald-400/30 bg-emerald-500/15 text-emerald-200",
        amber: "border-amber-400/30 bg-amber-500/15 text-amber-200",
        rose: "border-rose-400/30 bg-rose-500/15 text-rose-200",
      },
    },
    defaultVariants: {
      tone: "neutral",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, tone, ...props }: BadgeProps) {
  return (
    <span className={cn(badgeVariants({ tone }), className)} {...props} />
  );
}
