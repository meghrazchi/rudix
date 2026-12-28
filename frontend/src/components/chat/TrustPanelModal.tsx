"use client";

import type { ComponentProps } from "react";

import dynamic from "next/dynamic";

import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import type { TrustPanelModalContent } from "@/components/chat/TrustPanelModalContent";

type TrustPanelModalProps = ComponentProps<typeof TrustPanelModalContent>;

/** "Explain answer" drawer; the implementation loads when first opened (R07-03). */
export const TrustPanelModal = dynamic<TrustPanelModalProps>(
  () =>
    import("@/components/chat/TrustPanelModalContent").then(
      (module) => module.TrustPanelModalContent,
    ),
  {
    ssr: false,
    loading: () => (
      <div className="bg-app-overlay fixed inset-0 z-50 flex justify-end">
        <div className="bg-app-surface h-full w-full p-6 shadow-xl sm:max-w-[720px]">
          <SkeletonBlock rows={6} />
        </div>
      </div>
    ),
  },
);
