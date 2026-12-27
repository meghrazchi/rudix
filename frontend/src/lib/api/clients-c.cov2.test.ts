import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import * as connectorSetup from "@/lib/api/connector-setup";
import * as connectors from "@/lib/api/connectors";
import * as documents from "@/lib/api/documents";
import * as evaluations from "@/lib/api/evaluations";
import * as flags from "@/lib/api/feature-flags";
import * as feedback from "@/lib/api/feedback";
import * as freshness from "@/lib/api/freshness-thresholds";
import * as health from "@/lib/api/health";

type Call = [string, Record<string, unknown> | undefined];
function last(): Call {
  return apiRequest.mock.calls.at(-1) as Call;
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
});

describe("connectors client", () => {
  it("covers the connection lifecycle endpoints", async () => {
    await connectors.beginConnectorOAuthConnect({ provider_key: "g" } as never);
    expect(last()).toEqual([
      "/connectors/oauth/connect",
      { method: "POST", json: { provider_key: "g" } },
    ]);
    await connectors.createConnectorConnection({ name: "n" } as never);
    expect(last()).toEqual([
      "/connectors/connections",
      { method: "POST", json: { name: "n" } },
    ]);
    await connectors.listConnectorConnections();
    expect(last()[0]).toBe("/connectors/connections");
    await connectors.listAvailableConnectorConnections();
    expect(last()[0]).toBe("/connectors/available");
    await connectors.getConnectorConnection("c/1");
    expect(last()[0]).toBe("/connectors/connections/c%2F1");
    await connectors.refreshConnectorCredential("c1");
    expect(last()).toEqual(["/connectors/c1/refresh", { method: "POST" }]);
    await connectors.disconnectConnector("c1");
    expect(last()).toEqual(["/connectors/c1/disconnect", { method: "POST" }]);
    await connectors.deleteConnectorConnection("c/1");
    expect(last()).toEqual([
      "/connectors/connections/c%2F1",
      { method: "DELETE" },
    ]);
    await connectors.getPermissionReview("c/1");
    expect(last()[0]).toBe("/connectors/c%2F1/permission-review");
    await connectors.confirmPermissionReview("c/1");
    expect(last()).toEqual([
      "/connectors/c%2F1/permission-review/confirm",
      { method: "POST" },
    ]);
  });

  it("builds discovery URLs with all optional params", async () => {
    await connectors.discoverConnectorSources("c1", "p/k", "folders", {
      cursor: "cur",
      siteId: "s",
      driveId: "d",
      folderId: "f",
      pageSize: 25,
    });
    expect(last()[0]).toBe(
      "/connectors/connections/c1/providers/p%2Fk/discover/folders?cursor=cur&site_id=s&drive_id=d&folder_id=f&page_size=25",
    );
    await connectors.discoverConnectorSources("c1", "pk", "sites", {
      cursor: null,
      siteId: null,
      driveId: null,
      folderId: null,
    });
    expect(last()[0]).toBe(
      "/connectors/connections/c1/providers/pk/discover/sites",
    );
    await connectors.discoverConnectorSources("c1", "pk", "drives");
    expect(last()[0]).toBe(
      "/connectors/connections/c1/providers/pk/discover/drives",
    );
  });
});

describe("connector setup client", () => {
  it("reads and saves the setup and pages through the sources", async () => {
    await connectorSetup.getConnectorSetup("c/1");
    expect(last()[0]).toBe("/connectors/c%2F1/setup");
    await connectorSetup.saveConnectorSettings("c1", { rooms: ["R1"] });
    expect(last()).toEqual([
      "/connectors/c1/setup",
      { method: "PUT", json: { settings: { rooms: ["R1"] } } },
    ]);
    await connectorSetup.listSelectableSources("c1");
    expect(last()[0]).toBe("/connectors/c1/sources");
    await connectorSetup.listSelectableSources("c1", {
      query: "a b",
      cursor: "n",
    });
    expect(last()[0]).toBe("/connectors/c1/sources?query=a+b&cursor=n");
  });
});

describe("documents client", () => {
  it("uploads with every metadata field", async () => {
    const file = new File(["x"], "a.txt", { type: "text/plain" });
    const signal = new AbortController().signal;
    await documents.uploadDocument(
      file,
      {
        collection_id: "c",
        source: "web",
        language: "de",
        retention_class: "long",
        notes: "n",
        tags: ["a", "b"],
      } as never,
      signal,
    );
    const [path, opts] = last() as [
      string,
      { method: string; body: FormData; signal: AbortSignal },
    ];
    expect(path).toBe("/documents/upload");
    expect(opts.method).toBe("POST");
    expect(opts.signal).toBe(signal);
    expect(opts.body.get("file")).toBeInstanceOf(File);
    expect(
      Object.fromEntries(
        [...opts.body.entries()].filter(([k]) => k !== "file"),
      ),
    ).toEqual({
      collection_id: "c",
      source: "web",
      language: "de",
      retention_class: "long",
      notes: "n",
      tags: "a,b",
    });
  });

  it("uploads without metadata or with empty tags", async () => {
    const file = new File(["x"], "a.txt");
    await documents.uploadDocument(file);
    expect([...(last()[1]!.body as FormData).keys()]).toEqual(["file"]);
    await documents.uploadDocument(file, { tags: [] } as never);
    expect([...(last()[1]!.body as FormData).keys()]).toEqual(["file"]);
  });

  it("covers read and admin endpoints", async () => {
    const signal = new AbortController().signal;
    await documents.getCitationPreview("d/1", "c/1", { signal });
    expect(last()).toEqual([
      "/documents/d%2F1/citations/c%2F1/preview",
      { signal },
    ]);
    await documents.getCitationPreview("d1", "c1");
    expect(last()[1]).toEqual({ signal: undefined });
    await documents.reindexDocumentGraph("d/1");
    expect(last()).toEqual([
      "/documents/d%2F1/graph/reindex",
      { method: "POST" },
    ]);
    await documents.downloadDocumentFile("d/1");
    expect(last()).toEqual([
      "/documents/d%2F1/download",
      { responseType: "blob" },
    ]);
    await documents.bulkDeleteDocuments(["a", "b"]);
    expect(last()).toEqual([
      "/documents/bulk-delete",
      { method: "POST", json: { document_ids: ["a", "b"] } },
    ]);
    await documents.listAdminDocumentDeletion({
      include_failed: true,
      limit: 2,
      offset: 3,
    });
    expect(last()).toEqual([
      "/admin/documents/deletion",
      { query: { include_failed: true, limit: 2, offset: 3 } },
    ]);
    await documents.listAdminDocumentDeletion();
    expect(last()[1]).toEqual({
      query: { include_failed: undefined, limit: undefined, offset: undefined },
    });
    await documents.retryDeleteDocument("d/1");
    expect(last()).toEqual([
      "/admin/documents/deletion/d%2F1/retry",
      { method: "POST" },
    ]);
    await documents.overrideDocumentLanguage("d/1", {
      language: "de",
    } as never);
    expect(last()).toEqual([
      "/admin/documents/d%2F1/language",
      { method: "PATCH", json: { language: "de" } },
    ]);
    await documents.configureDocumentOcr("d/1", { languages: ["de"] } as never);
    expect(last()).toEqual([
      "/admin/documents/d%2F1/ocr-config",
      { method: "PATCH", json: { languages: ["de"] } },
    ]);
    await documents.retryDocumentOcr("d/1");
    expect(last()).toEqual([
      "/admin/documents/d%2F1/ocr-retry",
      { method: "POST" },
    ]);
    await documents.updateDocumentTrustStatus("d/1", {
      status: "stale",
    } as never);
    expect(last()).toEqual([
      "/admin/documents/d%2F1/trust-status",
      { method: "PATCH", json: { status: "stale" } },
    ]);
    await documents.bulkUpdateDocumentTrustStatus({ ids: ["a"] } as never);
    expect(last()).toEqual([
      "/admin/documents/bulk/trust-status",
      { method: "POST", body: JSON.stringify({ ids: ["a"] }) },
    ]);
    await documents.getDocumentVersions("d/1");
    expect(last()[0]).toBe("/documents/d%2F1/versions");
  });
});

describe("evaluations client", () => {
  it("covers evaluation set endpoints", async () => {
    await evaluations.createEvaluationSet({ name: "n" } as never);
    expect(last()).toEqual([
      "/evaluation-sets",
      { method: "POST", json: { name: "n" } },
    ]);
    await evaluations.listEvaluationSets({ limit: 2, offset: 4 });
    expect(last()[1]).toEqual({ query: { limit: 2, offset: 4 } });
    await evaluations.listEvaluationSets();
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
    await evaluations.updateEvaluationSet("s/1", { name: "m" } as never);
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1",
      { method: "PATCH", json: { name: "m" } },
    ]);
    await evaluations.deleteEvaluationSet("s/1");
    expect(last()).toEqual(["/evaluation-sets/s%2F1", { method: "DELETE" }]);
    await evaluations.publishEvaluationSet("s/1");
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1/publish",
      { method: "POST" },
    ]);
    await evaluations.duplicateEvaluationSet("s/1");
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1/duplicate",
      { method: "POST" },
    ]);
    await evaluations.importEvaluationCases("s/1", { rows: [] } as never);
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1/import",
      { method: "POST", json: { rows: [] } },
    ]);
    await evaluations.validateEvaluationDataset("s/1");
    expect(last()[0]).toBe("/evaluation-sets/s%2F1/validate");
    await evaluations.listDatasetVersions("s/1");
    expect(last()[0]).toBe("/evaluation-sets/s%2F1/versions");
    await evaluations.convertFeedbackToCases({ ids: [] } as never);
    expect(last()).toEqual([
      "/evaluation-sets/from-feedback",
      { method: "POST", json: { ids: [] } },
    ]);
  });

  it("covers question endpoints", async () => {
    await evaluations.createEvaluationQuestion("s/1", { q: "x" } as never);
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1/questions",
      { method: "POST", json: { q: "x" } },
    ]);
    await evaluations.listEvaluationQuestions("s/1", { limit: 1, offset: 2 });
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1/questions",
      { query: { limit: 1, offset: 2 } },
    ]);
    await evaluations.listEvaluationQuestions("s/1");
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
    await evaluations.updateEvaluationQuestion("s/1", "q/1", {
      q: "y",
    } as never);
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1/questions/q%2F1",
      { method: "PATCH", json: { q: "y" } },
    ]);
    await evaluations.deleteEvaluationQuestion("s/1", "q/1");
    expect(last()).toEqual([
      "/evaluation-sets/s%2F1/questions/q%2F1",
      { method: "DELETE" },
    ]);
  });

  it("covers run, comparison and benchmark endpoints", async () => {
    await evaluations.runEvaluation({ evaluation_set_id: "s" } as never);
    expect(last()).toEqual([
      "/evaluations/run",
      { method: "POST", json: { evaluation_set_id: "s" } },
    ]);
    await evaluations.getEvaluationRun("r/1", { limit: 3, offset: 6 });
    expect(last()).toEqual([
      "/evaluations/runs/r%2F1",
      { query: { limit: 3, offset: 6 } },
    ]);
    await evaluations.getEvaluationRun("r/1");
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined },
    });
    await evaluations.listEvaluationRuns({
      evaluation_set_id: "s",
      status: "done",
      limit: 1,
      offset: 2,
    });
    expect(last()).toEqual([
      "/evaluations/runs",
      {
        query: { evaluation_set_id: "s", status: "done", limit: 1, offset: 2 },
      },
    ]);
    await evaluations.listEvaluationRuns();
    expect(last()[1]).toEqual({
      query: {
        evaluation_set_id: undefined,
        status: undefined,
        limit: undefined,
        offset: undefined,
      },
    });
    await evaluations.compareEvaluationRuns("a", "b", {
      difficulty: "hard",
      tags: "t",
      case_status: "regression",
      failure_type: "f",
    });
    expect(last()).toEqual([
      "/evaluations/compare",
      {
        query: {
          run_a: "a",
          run_b: "b",
          difficulty: "hard",
          tags: "t",
          case_status: "regression",
          failure_type: "f",
        },
      },
    ]);
    await evaluations.compareEvaluationRuns("a", "b", {
      difficulty: null,
      tags: null,
      failure_type: null,
    });
    expect(last()[1]).toEqual({
      query: {
        run_a: "a",
        run_b: "b",
        difficulty: undefined,
        tags: undefined,
        case_status: undefined,
        failure_type: undefined,
      },
    });
    await evaluations.compareEvaluationRuns("a", "b");
    expect((last()[1] as { query: { run_a: string } }).query.run_a).toBe("a");
    await evaluations.listBenchmarkSuites();
    expect(last()[0]).toBe("/evaluations/benchmark-suites");
    await evaluations.triggerBenchmarkRun("s/1", { top_k: 3 } as never);
    expect(last()).toEqual([
      "/evaluations/benchmark-suites/s%2F1/run",
      { method: "POST", json: { top_k: 3 } },
    ]);
    await evaluations.getModelProfileComparisonReport("set1");
    expect(last()).toEqual([
      "/evaluations/model-profile-report",
      { query: { evaluation_set_id: "set1" } },
    ]);
    await evaluations.getModelProfileComparisonReport(null);
    expect(last()[1]).toEqual({ query: undefined });
    await evaluations.getModelProfileComparisonReport();
    expect(last()[1]).toEqual({ query: undefined });
  });
});

describe("flags, feedback, freshness and health clients", () => {
  it("covers feature flags", async () => {
    await flags.listAdminFeatureFlags();
    expect(last()).toEqual(["/admin/feature-flags", { method: "GET" }]);
    await flags.setAdminFeatureFlag("a/b", { enabled: true } as never);
    expect(last()).toEqual([
      "/admin/feature-flags/a%2Fb",
      { method: "PUT", body: JSON.stringify({ enabled: true }) },
    ]);
    await flags.clearAdminFeatureFlag("a/b");
    expect(last()).toEqual([
      "/admin/feature-flags/a%2Fb",
      { method: "DELETE" },
    ]);
    await flags.getPublicFeatureFlags();
    expect(last()).toEqual(["/feature-flags", { method: "GET" }]);
  });

  it("covers feedback", async () => {
    await feedback.submitMessageFeedback("m/1", { rating: "up" } as never);
    expect(last()).toEqual([
      "/chat/messages/m%2F1/feedback",
      { method: "PUT", json: { rating: "up" } },
    ]);
    await feedback.deleteMessageFeedback("m/1");
    expect(last()).toEqual([
      "/chat/messages/m%2F1/feedback",
      { method: "DELETE" },
    ]);
    await feedback.listSessionFeedback("s/1");
    expect(last()[0]).toBe("/chat/sessions/s%2F1/feedback");
    await feedback.getFeedbackMetrics(7);
    expect(last()).toEqual([
      "/feedback-review/metrics",
      { query: { days: 7 } },
    ]);
    await feedback.getFeedbackMetrics();
    expect(last()[1]).toEqual({ query: { days: 30 } });
  });

  it("covers freshness thresholds and health diagnostics", async () => {
    await freshness.getFreshnessThresholds();
    expect(last()[0]).toBe("/admin/settings/freshness-thresholds");
    await freshness.patchFreshnessThresholds({ stale_days: 5 } as never);
    expect(last()).toEqual([
      "/admin/settings/freshness-thresholds",
      { method: "PATCH", body: JSON.stringify({ stale_days: 5 }) },
    ]);
    await health.getConfigSnapshot();
    expect(last()).toEqual([
      "/configz",
      { attachAuth: false, attachOrganizationId: false },
    ]);
    await health.createSentryTestEvent();
    expect(last()).toEqual([
      "/sentry-test",
      { method: "POST", attachAuth: false, attachOrganizationId: false },
    ]);
  });
});
