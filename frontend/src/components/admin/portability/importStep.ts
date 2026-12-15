import type { OrgPortabilityJob } from "@/lib/schemas/org-portability";

export type ImportStep =
  | "upload"
  | "validating"
  | "report"
  | "applying"
  | "done"
  | "failed";

/** Where an import job is in the wizard, derived only from the served job. */
export function importStep(job: OrgPortabilityJob): ImportStep {
  switch (job.status) {
    case "completed":
      return "done";
    case "validated":
    case "validation_failed":
      return "report";
    case "queued":
    case "running":
      if (job.stage === "upload") return "upload";
      return job.parameters.apply ? "applying" : "validating";
    default:
      return "failed";
  }
}

/** Jobs the wizard adopts after a reload: still in progress or waiting for the owner. */
export function isOpenImport(job: OrgPortabilityJob): boolean {
  return (
    job.job_type === "import" && !["failed", "expired"].includes(job.status)
  );
}
