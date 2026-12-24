import * as React from "react";
import { cn } from "@/lib/utils";

export function GlassCard({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "rounded-2xl border border-white/10 bg-[#0D1528]/70 backdrop-blur-xl shadow-[0_8px_32px_rgba(2,6,23,0.45)]",
        className
      )}
      {...props}
    />
  );
}
