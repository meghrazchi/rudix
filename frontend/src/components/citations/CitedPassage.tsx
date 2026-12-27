"use client";

import dynamic from "next/dynamic";

import type { CitedPassageProps } from "@/components/citations/CitedPassageView";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";

/** The cited passage, loaded when a citation is first opened (chat bundle size). */
export const CitedPassage = dynamic<CitedPassageProps>(
  () =>
    import("@/components/citations/CitedPassageView").then(
      (module) => module.CitedPassageView,
    ),
  { ssr: false, loading: () => <SkeletonBlock rows={4} /> },
);
