"use client";

import dynamic from "next/dynamic";

import { SkeletonBlock } from "@/components/states/SkeletonBlock";

function SectionPlaceholder() {
  return <SkeletonBlock rows={4} />;
}

/**
 * Full export and import load on demand, so the base page stays within its bundle budget
 * (the archive reader, hashing and upload code is only needed once an admin uses them).
 */
export const FullExportSection = dynamic(
  () =>
    import("@/components/admin/portability/FullExportSection").then(
      (module) => module.FullExportSection,
    ),
  { ssr: false, loading: SectionPlaceholder },
);

export const OrgImportWizard = dynamic(
  () =>
    import("@/components/admin/portability/OrgImportWizard").then(
      (module) => module.OrgImportWizard,
    ),
  { ssr: false, loading: SectionPlaceholder },
);
