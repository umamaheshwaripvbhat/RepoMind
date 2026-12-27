"use client";

import { motion, useReducedMotion } from "framer-motion";

interface ShinyTextProps {
  text: string;
  className?: string;
  speedSeconds?: number;
}

/**
 * Animated shiny gradient text using Framer Motion.
 * Sweeps a 100deg #ffffff highlight across a #64CEFB base continuously.
 */
export function ShinyText({
  text,
  className = "",
  speedSeconds = 3,
}: ShinyTextProps) {
  const prefersReducedMotion = useReducedMotion();

  return (
    <motion.span
      className={`inline-block bg-clip-text text-transparent ${className}`}
      style={{
        backgroundImage:
          "linear-gradient(100deg, #64CEFB 0%, #64CEFB 38%, #ffffff 50%, #64CEFB 62%, #64CEFB 100%)",
        backgroundSize: "250% 100%",
        WebkitBackgroundClip: "text",
        WebkitTextFillColor: "transparent",
      }}
      initial={{ backgroundPosition: "120% 50%" }}
      animate={
        prefersReducedMotion
          ? { backgroundPosition: "50% 50%" }
          : { backgroundPosition: ["120% 50%", "-120% 50%"] }
      }
      transition={
        prefersReducedMotion
          ? undefined
          : {
              duration: speedSeconds,
              repeat: Infinity,
              ease: "linear",
            }
      }
    >
      {text}
    </motion.span>
  );
}
