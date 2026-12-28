"use client";

import dynamic from "next/dynamic";

import type { CitedPassageProps } from "@/components/citations/CitedPassageView";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";

const loadView = () => import("@/components/citations/CitedPassageView");

/** Fetches the code of the passage view before a citation is opened. */
export function preloadCitedPassage(): void {
  void loadView();
}

/** The cited passage, loaded when a citation is first opened (chat bundle size). */
export const CitedPassage = dynamic<CitedPassageProps>(
  () => loadView().then((module) => module.CitedPassageView),
  { ssr: false, loading: () => <SkeletonBlock rows={4} /> },
);
