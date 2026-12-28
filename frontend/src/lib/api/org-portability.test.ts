// @vitest-environment node
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
} from "vitest";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";

import { ApiClientError } from "@/lib/api/errors";
import { uploadImportArchive, chunkSizeFor } from "@/lib/api/org-import-upload";
import {
  appendImportChunk,
  applyImport,
  buildFullExportRequest,
  cancelPortabilityJob,
  createFullExport,
  createImportUpload,
  downloadFullExport,
  downloadFullExportToSink,
  finalizeImportUpload,
  getImportJob,
  getOrgPortabilityJob,
  listOrgPortabilityJobs,
  probeImportApiEnabled,
  readExpectedOffset,
  validateImport,
} from "@/lib/api/org-portability";
import { sha256File } from "@/lib/crypto/sha256";
import { EXPORT_FORM_DEFAULTS } from "@/lib/schemas/org-portability";

const base = "http://api.test";
const P = `${base}/admin/portability`;

const JOB = {
  job_id: "j1",
  job_type: "export",
  status: "running",
  kind: "full",
  stage: "tables",
  progress: { tables_total: 10, tables_done: 3 },
  created_at: "2026-12-01T10:00:00Z",
  download_available: false,
  parameters: {},
};
const STATUS = (received: number, total = 10) => ({
  job_id: "j1",
  received,
  total,
  complete: received >= total,
  sha256: null,
  max_chunk_bytes: 4,
  min_part_bytes: 2,
});

let seen: { path: string; headers: Headers; body: string; search: string }[] =
  [];
let uploadState = { received: 0, mismatchOnce: false, calls: 0 };
let chunks: number[] = [];

async function note(request: Request, raw = false) {
  const url = new URL(request.url);
  seen.push({
    path: url.pathname,
    headers: request.headers,
    body: raw ? "" : await request.text(),
    search: url.search,
  });
}

const server = setupServer(
  http.get(`${P}/jobs`, () =>
    HttpResponse.json({ items: [JOB], total: 1, limit: 25, offset: 0 }),
  ),
  http.get(`${P}/jobs/j1`, () => HttpResponse.json(JOB)),
  http.post(`${P}/exports`, async ({ request }) => {
    await note(request);
    return HttpResponse.json(JOB, { status: 201 });
  }),
  http.get(
    `${P}/exports/j1/download`,
    () => new HttpResponse(new Blob(["abc"])),
  ),
  http.post(`${P}/jobs/j1/cancel`, () =>
    HttpResponse.json({ job: JOB }, { status: 202 }),
  ),
  http.post(`${P}/imports/uploads`, async ({ request }) => {
    await note(request);
    return HttpResponse.json(STATUS(0), { status: 201 });
  }),
  http.put(`${P}/imports/j1/chunks`, async ({ request }) => {
    await note(request, true);
    const offset = Number(new URL(request.url).searchParams.get("offset"));
    const size = (await request.arrayBuffer()).byteLength;
    uploadState.calls += 1;
    if (uploadState.mismatchOnce && uploadState.calls === 2) {
      return HttpResponse.json(
        {
          detail: {
            code: "upload_offset_mismatch",
            message: "m",
            expected_offset: 4,
          },
        },
        { status: 409 },
      );
    }
    if (offset !== uploadState.received) {
      return HttpResponse.json(
        {
          detail: {
            code: "upload_offset_mismatch",
            message: "m",
            expected_offset: uploadState.received,
          },
        },
        { status: 409 },
      );
    }
    chunks.push(size);
    uploadState.received += size;
    return HttpResponse.json(STATUS(uploadState.received));
  }),
  http.post(`${P}/imports/j1/finalize`, async ({ request }) => {
    await note(request);
    return HttpResponse.json({ ...STATUS(10), sha256: "x" });
  }),
  http.post(`${P}/imports/j1/validate`, async ({ request }) => {
    await note(request);
    return HttpResponse.json(
      { job: { ...JOB, job_type: "import" } },
      { status: 202 },
    );
  }),
  http.post(`${P}/imports/j1/apply`, async ({ request }) => {
    await note(request);
    return HttpResponse.json(
      { job: { ...JOB, job_type: "import" } },
      { status: 202 },
    );
  }),
  http.get(`${P}/imports/j1`, () =>
    HttpResponse.json({
      job: { ...JOB, job_type: "import" },
      upload: STATUS(10),
      report: {
        ok: true,
        archive: {},
        plan: {
          organization: {},
          id_mode: "preserve",
          embedding: { decision: "reuse" },
          identity: { users_in_archive: 1 },
        },
      },
    }),
  ),
);

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());
beforeEach(() => {
  process.env.NEXT_PUBLIC_API_URL = base;
  seen = [];
  chunks = [];
  uploadState = { received: 0, mismatchOnce: false, calls: 0 };
});

describe("org portability client", () => {
  it("builds the export request with dates and scopes", () => {
    const body = buildFullExportRequest({
      ...EXPORT_FORM_DEFAULTS,
      passphrase: "p".repeat(12),
      dateFrom: "2026-01-01",
      dateTo: "2026-02-01",
      dateScopes: ["chat"],
    });
    expect(body.options.date_from).toBe("2026-01-01T00:00:00Z");
    expect(body.options.date_to).toBe("2026-02-01T23:59:59Z");
    expect(body.options.date_scopes).toEqual(["chat"]);
    expect(
      buildFullExportRequest(EXPORT_FORM_DEFAULTS).options.date_from,
    ).toBeNull();
  });

  it("lists, reads, creates with the re-auth header, cancels and downloads", async () => {
    expect((await listOrgPortabilityJobs({ limit: 25 })).items[0]?.stage).toBe(
      "tables",
    );
    expect((await getOrgPortabilityJob("j1")).kind).toBe("full");
    const request = buildFullExportRequest({
      ...EXPORT_FORM_DEFAULTS,
      passphrase: "x".repeat(12),
    });
    await createFullExport(request, "tok");
    const sent = seen[0]!;
    expect(sent.headers.get("x-rudix-reauth")).toBe("tok");
    expect(JSON.parse(sent.body).kind).toBe("full");
    await createFullExport(request);
    expect(seen[1]!.headers.get("x-rudix-reauth")).toBeNull();
    expect((await cancelPortabilityJob("j1")).job_id).toBe("j1");
    expect(await (await downloadFullExport("j1")).text()).toBe("abc");
  });

  it("streams a download into a sink and maps failures", async () => {
    const chunks: string[] = [];
    const sink = {
      createWritable: async () => ({
        write: async (chunk: Uint8Array) => {
          chunks.push(new TextDecoder().decode(chunk));
        },
        close: async () => undefined,
        abort: async () => undefined,
      }),
    };
    expect(await downloadFullExportToSink("j1", sink)).toBe(3);
    expect(chunks.join("")).toBe("abc");
    server.use(
      http.get(`${P}/exports/j1/download`, () =>
        HttpResponse.json(
          { error: { code: "archive_expired" } },
          { status: 410 },
        ),
      ),
    );
    await expect(downloadFullExportToSink("j1", sink)).rejects.toMatchObject({
      status: 410,
    });
  });

  it("covers the import endpoints", async () => {
    expect((await createImportUpload(10)).max_chunk_bytes).toBe(4);
    expect(
      (await appendImportChunk("j1", 0, new Blob(["abcd"]))).received,
    ).toBe(4);
    expect(seen[1]!.search).toBe("?offset=0");
    expect(seen[1]!.headers.get("content-type")).toContain("octet-stream");
    expect(
      (await finalizeImportUpload("j1", { total_size: 10, sha256: "a" }))
        .sha256,
    ).toBe("x");
    expect((await validateImport("j1", "pw")).job_type).toBe("import");
    await applyImport("j1", { passphrase: "pw", allow_existing: ["a@b.co"] });
    expect(JSON.parse(seen.at(-1)!.body)).toEqual({
      passphrase: "pw",
      allow_existing: ["a@b.co"],
    });
    const view = await getImportJob("j1");
    expect(view.report?.plan?.id_mode).toBe("preserve");
    expect(view.report?.errors).toEqual([]);
  });

  it("rejects malformed payloads", async () => {
    server.use(
      http.get(`${P}/jobs/j1`, () => HttpResponse.json({ nope: true })),
    );
    await expect(getOrgPortabilityJob("j1")).rejects.toThrow();
  });

  it("tells a disabled import API (bare 404) from an enabled one", async () => {
    server.use(
      http.get(`${P}/imports/:id`, () =>
        HttpResponse.json({ detail: "Not Found" }, { status: 404 }),
      ),
    );
    expect(await probeImportApiEnabled()).toBe(false);
    server.use(
      http.get(`${P}/imports/:id`, () =>
        HttpResponse.json(
          {
            detail: { code: "not_found", message: "Portability job not found" },
          },
          { status: 404 },
        ),
      ),
    );
    expect(await probeImportApiEnabled()).toBe(true);
    server.use(
      http.get(`${P}/imports/:id`, () =>
        HttpResponse.json(null, { status: 403 }),
      ),
    );
    await expect(probeImportApiEnabled()).rejects.toBeInstanceOf(
      ApiClientError,
    );
    server.use(
      http.get(`${P}/imports/:id`, () =>
        HttpResponse.json({
          job: { ...JOB, job_type: "import" },
        }),
      ),
    );
    expect(await probeImportApiEnabled()).toBe(true);
  });

  it("reads the expected offset only from an offset mismatch", () => {
    const make = (status: number, code: string, details: unknown) =>
      new ApiClientError({
        status,
        code,
        message: "m",
        details,
        requestId: null,
        userMessage: "m",
        actionMessage: null,
        retryable: false,
      });
    expect(
      readExpectedOffset(
        make(409, "upload_offset_mismatch", { expected_offset: 7 }),
      ),
    ).toBe(7);
    expect(
      readExpectedOffset(make(409, "upload_offset_mismatch", {})),
    ).toBeNull();
    expect(
      readExpectedOffset(make(409, "upload_closed", { expected_offset: 7 })),
    ).toBeNull();
    expect(
      readExpectedOffset(make(500, "upload_offset_mismatch", {})),
    ).toBeNull();
    expect(readExpectedOffset(new Error("x"))).toBeNull();
  });
});

describe("uploadImportArchive", () => {
  const data = "0123456789";

  it("slices by max_chunk_bytes, reports progress and finalizes with the checksum", async () => {
    const phases: string[] = [];
    const status = await uploadImportArchive(new Blob([data]), {
      onProgress: (p) => phases.push(p.phase),
    });
    expect(chunks).toEqual([4, 4, 2]);
    expect(status.complete).toBe(true);
    expect(phases).toContain("hashing");
    expect(phases.at(-1)).toBe("finalizing");
    const finalize = JSON.parse(seen.at(-1)!.body);
    expect(finalize).toEqual({
      total_size: 10,
      sha256: await sha256File(new Blob([data])),
    });
  });

  it("resumes from the expected offset after a 409", async () => {
    uploadState.mismatchOnce = true;
    await uploadImportArchive(new Blob([data]));
    expect(chunks.reduce((a, b) => a + b, 0)).toBe(10);
  });

  it("starts from a resumed upload without creating a new one", async () => {
    uploadState.received = 4;
    await uploadImportArchive(new Blob([data]), { resume: STATUS(4) });
    expect(seen.some((s) => s.path.endsWith("/uploads"))).toBe(false);
    expect(chunks).toEqual([4, 2]);
  });

  it("gives up after too many corrections and rethrows other errors", async () => {
    server.use(
      http.put(`${P}/imports/j1/chunks`, () =>
        HttpResponse.json(
          { detail: { code: "upload_offset_mismatch", expected_offset: 0 } },
          { status: 409 },
        ),
      ),
    );
    await expect(
      uploadImportArchive(new Blob([data]), { maxResyncs: 2 }),
    ).rejects.toBeInstanceOf(ApiClientError);
    server.use(
      http.put(`${P}/imports/j1/chunks`, () =>
        HttpResponse.json(
          { detail: { code: "upload_too_large" } },
          { status: 413 },
        ),
      ),
    );
    await expect(uploadImportArchive(new Blob([data]))).rejects.toMatchObject({
      status: 413,
    });
  });

  it("stops when aborted", async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(
      uploadImportArchive(new Blob([data]), { signal: controller.signal }),
    ).rejects.toThrow();
    const late = new AbortController();
    await expect(
      uploadImportArchive(new Blob([data]), {
        signal: late.signal,
        onProgress: (p) => {
          if (p.phase === "uploading" && p.done === 10) late.abort();
        },
      }),
    ).rejects.toThrow("Aborted");
  });

  it("never uses a chunk below the minimum part size", () => {
    expect(
      chunkSizeFor({ ...STATUS(0), max_chunk_bytes: 1, min_part_bytes: 5 }),
    ).toBe(5);
  });
});
