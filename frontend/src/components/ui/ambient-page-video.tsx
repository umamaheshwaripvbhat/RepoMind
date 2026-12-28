"use client";

import { useEffect, useRef } from "react";
import Hls from "hls.js";

interface AmbientPageVideoProps {
  src: string;
  hlsSrc?: string;
  poster?: string;
  opacityClass?: string;
  scrimClass?: string;
}

/**
 * Full-viewport fixed ambient video backdrop (`fixed inset-0 z-0`) so the live
 * motion stays continuous behind the entire page as the user scrolls through
 * frosted glass cards. Honors `prefers-reduced-motion: reduce`.
 */
export function AmbientPageVideo({
  src,
  hlsSrc,
  poster,
  opacityClass = "opacity-75",
  scrimClass = "bg-gradient-to-b from-black/40 via-black/45 to-black/75",
}: AmbientPageVideoProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    const mq =
      typeof window !== "undefined" && window.matchMedia
        ? window.matchMedia("(prefers-reduced-motion: reduce)")
        : null;

    const syncMotion = () => {
      if (mq?.matches) {
        video.pause();
      } else {
        void video.play().catch(() => {});
      }
    };

    let hls: Hls | null = null;
    const loadMp4 = () => {
      if (video.src !== src) {
        video.src = src;
        syncMotion();
      }
    };

    if (hlsSrc) {
      if (video.canPlayType("application/vnd.apple.mpegurl")) {
        video.src = hlsSrc;
        video.addEventListener("error", loadMp4, { once: true });
        syncMotion();
      } else if (Hls.isSupported()) {
        hls = new Hls({ enableWorker: true, lowLatencyMode: false });
        hls.loadSource(hlsSrc);
        hls.attachMedia(video);
        hls.on(Hls.Events.MANIFEST_PARSED, syncMotion);
        hls.on(Hls.Events.ERROR, (_event, data) => {
          if (data.fatal) {
            hls?.destroy();
            hls = null;
            loadMp4();
          }
        });
      } else {
        loadMp4();
      }
    } else {
      loadMp4();
    }

    if (mq?.addEventListener) {
      mq.addEventListener("change", syncMotion);
    }

    return () => {
      video.removeEventListener("error", loadMp4);
      if (mq?.removeEventListener) {
        mq.removeEventListener("change", syncMotion);
      }
      if (hls) {
        hls.destroy();
      }
    };
  }, [src, hlsSrc]);

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0 overflow-hidden bg-black"
    >
      <video
        ref={videoRef}
        className={`h-full w-full object-cover object-center ${opacityClass}`}
        autoPlay
        muted
        loop
        playsInline
        preload="auto"
        poster={poster}
      />
      <div className={`absolute inset-0 ${scrimClass}`} />
    </div>
  );
}
