"use client";

import dynamic from "next/dynamic";

/** "Share session" dialog; the implementation loads when first opened. */
export const ShareModalLazy = dynamic(
  () =>
    import("@/components/chat/ShareModal").then((module) => module.ShareModal),
  { ssr: false },
);
