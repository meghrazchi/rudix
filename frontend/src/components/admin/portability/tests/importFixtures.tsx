import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";

import { OrgImportWizard } from "@/components/admin/portability/OrgImportWizard";
import { makeJob } from "@/components/admin/portability/tests/helpers";
import type { ImportJobView } from "@/lib/schemas/org-portability";

export const upload = (received: number, complete = false) => ({
  job_id: "imp-1",
  received,
  total: 10,
  complete,
  sha256: null,
  max_chunk_bytes: 4,
  min_part_bytes: 2,
});

export const report = {
  ok: true,
  archive: {
    format_version: "2.0",
    exported_at: "2026-11-01T00:00:00Z",
    total_rows: 42,
    partial: true,
  },
  errors: [
    {
      code: "e1",
      severity: "error" as const,
      message: "Bad thing",
      table: "t",
      column: null,
      count: 2,
    },
  ],
  warnings: [
    {
      code: "w1",
      severity: "warning" as const,
      message: "Careful",
      table: null,
      column: null,
      count: null,
    },
  ],
  infos: [
    {
      code: "i1",
      severity: "info" as const,
      message: "FYI",
      table: null,
      column: null,
      count: null,
    },
  ],
  plan: {
    id_mode: "remap" as const,
    organization: {
      name: "Acme",
      slug: "acme",
      slug_conflict: true,
      suggested_slug: "acme-2",
      domains: [],
      domain_conflict_count: 0,
    },
    tables: [{ table: "documents", rows_in_archive: 5, to_create: 5 }],
    embedding: {
      decision: "re_embed" as const,
      reason: "model differs",
      vector_points: 1,
      chunks_to_embed: 2,
    },
    identity: { users_in_archive: 3, matched: 1, to_create: 2 },
    follow_ups: [
      {
        code: "rotate_api_keys",
        message: "API keys were imported as revoked.",
        count: 2,
      },
      {
        code: "reshare_links",
        message: "Share links get new tokens.",
        count: 1,
      },
      {
        code: "set_passwords",
        message: "New members have no password.",
        count: null,
      },
    ],
  },
};

export function view(
  overrides: Omit<Partial<ImportJobView>, "job"> & {
    job?: Partial<ReturnType<typeof makeJob>>;
  } = {},
): ImportJobView {
  const { job, ...rest } = overrides;
  return {
    job: makeJob({ job_id: "imp-1", job_type: "import", kind: "full", ...job }),
    upload: upload(10, true),
    report: null,
    ...rest,
  } as ImportJobView;
}

export function renderWizard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <OrgImportWizard />
      </QueryClientProvider>,
    ),
  };
}

export const importJob = (overrides = {}) =>
  makeJob({
    job_id: "imp-1",
    job_type: "import",
    status: "queued",
    stage: "upload",
    ...overrides,
  });
