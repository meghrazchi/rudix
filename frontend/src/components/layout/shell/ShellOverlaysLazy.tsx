"use client";

import dynamic from "next/dynamic";

/** Parts of the shell that load when they are opened for the first time. */
export const CommandPalette = dynamic(
  () =>
    import("@/components/layout/shell/CommandPalette").then(
      (module) => module.CommandPalette,
    ),
  { ssr: false },
);

export const HelpCenterDrawer = dynamic(
  () =>
    import("@/components/help/HelpCenterDrawer").then(
      (module) => module.HelpCenterDrawer,
    ),
  { ssr: false },
);

export const KeyboardShortcutsModal = dynamic(
  () =>
    import("@/components/help/KeyboardShortcutsModal").then(
      (module) => module.KeyboardShortcutsModal,
    ),
  { ssr: false },
);

export const OnboardingChecklist = dynamic(
  () =>
    import("@/components/onboarding/OnboardingChecklist").then(
      (module) => module.OnboardingChecklist,
    ),
  { ssr: false },
);
