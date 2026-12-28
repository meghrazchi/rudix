"use client";

import dynamic from "next/dynamic";

/** "Share answer" dialog; the implementation loads when first opened. */
export const AnswerShareModalLazy = dynamic(
  () =>
    import("@/components/chat/AnswerShareModal").then(
      (module) => module.AnswerShareModal,
    ),
  { ssr: false },
);
