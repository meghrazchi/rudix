import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
  getSessionRequestContext: () => sessionContext,
}));

let sessionContext: { token: string | null; organizationId: string | null } = {
  token: null,
  organizationId: null,
};
const runtime = { authProvider: "app", apiUrl: "http://api.test/v1/" };
vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => runtime,
}));

import * as apiKeys from "@/lib/api/api-keys";
import * as chunking from "@/lib/api/chunking-profiles";
import * as collections from "@/lib/api/collections";
import * as conflicts from "@/lib/api/conflicts";
import * as providers from "@/lib/api/connector-providers";
import * as connectorSync from "@/lib/api/connector-sync";
import * as errors from "@/lib/api/errors";
import * as events from "@/lib/api/events";

type Call = [string, Record<string, unknown> | undefined];
function last(): Call {
  return apiRequest.mock.calls.at(-1) as Call;
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
  sessionContext = { token: null, organizationId: null };
  runtime.authProvider = "app";
});

describe("api-keys client", () => {
  it("normalizes a fully populated list", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          id: "k1",
          organization_id: "o1",
          name: "n",
          description: "d",
          key_prefix: "rudix_ab",
          scopes: ["a", 1, "b"],
          status: "revoked",
          expires_at: "e",
          last_used_at: "l",
          created_by_id: "u",
          created_at: "c",
          updated_at: "up",
        },
      ],
      total: 9,
    });
    const out = await apiKeys.listApiKeys();
    expect(last()).toEqual([
      "/admin/api-keys",
      { method: "GET", retry: false },
    ]);
    expect(out.total).toBe(9);
    expect(out.items[0]).toEqual({
      id: "k1",
      organization_id: "o1",
      name: "n",
      description: "d",
      key_prefix: "rudix_ab",
      scopes: ["a", "b"],
      status: "revoked",
      expires_at: "e",
      last_used_at: "l",
      created_by_id: "u",
      created_at: "c",
      updated_at: "up",
    });
  });

  it("falls back for malformed payloads", async () => {
    apiRequest.mockResolvedValue({ items: [null, "x"] });
    const out = await apiKeys.listApiKeys();
    expect(out.total).toBe(2);
    expect(out.items[0]).toEqual({
      id: "",
      organization_id: "",
      name: "",
      description: null,
      key_prefix: "",
      scopes: [],
      status: "active",
      expires_at: null,
      last_used_at: null,
      created_by_id: null,
      created_at: "",
      updated_at: "",
    });
    apiRequest.mockResolvedValue("nope");
    expect(await apiKeys.listApiKeys()).toEqual({ items: [], total: 0 });
  });

  it("gets, creates, updates, revokes and rotates keys", async () => {
    apiRequest.mockResolvedValue({ id: "k/1", raw_key: "secret" });
    expect((await apiKeys.getApiKey("k/1")).id).toBe("k/1");
    expect(last()[0]).toBe("/admin/api-keys/k%2F1");
    const created = await apiKeys.createApiKey({
      name: "n",
      scopes: ["s"],
    } as never);
    expect(created.raw_key).toBe("secret");
    expect(last()[1]).toEqual({
      method: "POST",
      json: { name: "n", description: null, scopes: ["s"], expires_at: null },
      retry: false,
    });
    await apiKeys.updateApiKey("k/1", { name: "z" } as never);
    expect(last()).toEqual([
      "/admin/api-keys/k%2F1",
      { method: "PATCH", json: { name: "z" }, retry: false },
    ]);
    expect(await apiKeys.revokeApiKey("k/1")).toBeUndefined();
    expect(last()[1]).toEqual({ method: "DELETE", retry: false });
    apiRequest.mockResolvedValue({ id: "k1" });
    expect((await apiKeys.rotateApiKey("k1")).raw_key).toBe("");
    expect(last()).toEqual([
      "/admin/api-keys/k1/rotate",
      { method: "POST", retry: false },
    ]);
    apiRequest.mockResolvedValue(null);
    expect((await apiKeys.rotateApiKey("k1")).raw_key).toBe("");
  });
});

describe("chunking-profiles client", () => {
  const config = {
    strategy: "recursive",
    chunk_size_tokens: 500,
    chunk_overlap_tokens: 50,
  };
  const uuid = "11111111-1111-4111-8111-111111111111";
  const profile = {
    profile_id: uuid,
    organization_id: uuid,
    name: "P",
    slug: "p",
    config: { ...config, strategy_options: {} },
    is_default: false,
    is_system: false,
    created_at: "c",
    updated_at: "u",
    created_by_user_id: null,
    updated_by_user_id: null,
  };

  it("validates the request before sending and parses the response", async () => {
    apiRequest.mockResolvedValue(profile);
    const created = await chunking.createChunkingProfile({
      name: " P ",
      config,
    } as never);
    expect(created.profile_id).toBe(uuid);
    expect(last()[0]).toBe("/admin/chunking-profiles");
    expect(last()[1]).toMatchObject({
      method: "POST",
      retry: false,
      json: { name: "P", set_as_default: false },
    });
    apiRequest.mockClear();
    await expect(
      chunking.createChunkingProfile({ name: "", config } as never),
    ).rejects.toThrow();
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("updates, sets default and previews", async () => {
    apiRequest.mockResolvedValue(profile);
    await chunking.updateChunkingProfile("a/b", { name: "N" });
    expect(last()[0]).toBe("/admin/chunking-profiles/a%2Fb");
    expect(last()[1]).toEqual({
      method: "PUT",
      json: { name: "N" },
      retry: false,
    });
    await chunking.setDefaultChunkingProfile("a/b");
    expect(last()).toEqual([
      "/admin/chunking-profiles/a%2Fb/set-default",
      { method: "POST", retry: false },
    ]);
    apiRequest.mockResolvedValue({
      strategy_used: "recursive",
      chunk_count: 1,
      min_tokens: 1,
      max_tokens: 2,
      avg_tokens: 1.5,
      total_tokens: 3,
      sample_chunks: [],
      warnings: [],
    });
    const preview = await chunking.previewChunkingProfile({
      config,
      sample_text: "hello",
    } as never);
    expect(preview.reason_codes).toEqual([]);
    expect(last()[0]).toBe("/admin/chunking-profiles/preview");
    expect((last()[1] as { json: { file_type: string } }).json.file_type).toBe(
      "txt",
    );
    apiRequest.mockResolvedValue({ bad: true });
    await expect(
      chunking.previewChunkingProfile({ config, sample_text: "x" } as never),
    ).rejects.toThrow();
  });
});

describe("collections client", () => {
  it("covers CRUD and policy endpoints", async () => {
    await collections.getCollection("c/1");
    expect(last()[0]).toBe("/collections/c%2F1");
    await collections.createCollection({ name: "n" } as never);
    expect(last()).toEqual([
      "/collections",
      { method: "POST", json: { name: "n" } },
    ]);
    await collections.updateCollection("c/1", { name: "m" } as never);
    expect(last()).toEqual([
      "/collections/c%2F1",
      { method: "PATCH", json: { name: "m" } },
    ]);
    await collections.deleteCollection("c/1");
    expect(last()).toEqual(["/collections/c%2F1", { method: "DELETE" }]);
    await collections.getCollectionPolicy("c/1");
    expect(last()[0]).toBe("/collections/c%2F1/access-policy");
    await collections.updateCollectionPolicy("c/1", { x: 1 } as never);
    expect(last()).toEqual([
      "/collections/c%2F1/access-policy",
      { method: "PUT", json: { x: 1 } },
    ]);
  });

  it("covers document membership and dynamic rules", async () => {
    await collections.listCollectionDocuments("c/1", {
      limit: 5,
      offset: 1,
      freshness: "stale",
    });
    expect(last()).toEqual([
      "/collections/c%2F1/documents",
      { query: { limit: 5, offset: 1, freshness: "stale" } },
    ]);
    await collections.listCollectionDocuments("c/1");
    expect(last()[1]).toEqual({
      query: { limit: undefined, offset: undefined, freshness: undefined },
    });
    await collections.addDocumentToCollection("c/1", "d1");
    expect(last()).toEqual([
      "/collections/c%2F1/documents",
      { method: "POST", json: { document_id: "d1" } },
    ]);
    apiRequest.mockResolvedValue("x");
    expect(
      await collections.removeDocumentFromCollection("c/1", "d/1"),
    ).toBeUndefined();
    expect(last()).toEqual([
      "/collections/c%2F1/documents/d%2F1",
      { method: "DELETE" },
    ]);
    await collections.getDocumentCollections("d/1");
    expect(last()[0]).toBe("/documents/d%2F1/collections");
    await collections.setDocumentCollections("d/1", ["a", "b"]);
    expect(last()).toEqual([
      "/documents/d%2F1/collections",
      { method: "PUT", json: { collection_ids: ["a", "b"] } },
    ]);
    const rules = { operator: "AND", rules: [] } as never;
    await collections.setCollectionRules("c/1", rules);
    expect(last()).toEqual([
      "/collections/c%2F1/rules",
      { method: "PUT", json: { rule_schema: rules } },
    ]);
    await collections.previewCollectionRules("c/1", rules);
    expect(last()).toEqual([
      "/collections/c%2F1/rules/preview",
      { method: "POST", json: { rule_schema: rules, limit: 20 } },
    ]);
    await collections.previewCollectionRules("c/1", rules, 3);
    expect((last()[1] as { json: { limit: number } }).json.limit).toBe(3);
    await collections.refreshCollectionRules("c/1");
    expect(last()).toEqual([
      "/collections/c%2F1/rules/refresh",
      { method: "POST" },
    ]);
  });
});

describe("conflicts client", () => {
  it("normalizes a full conflict list and builds the query", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          id: "c1",
          organization_id: "o",
          subject_type: "user",
          subject_value: "v",
          user_id: "u",
          role_name: "r",
          resource_type: "document",
          resource_id: "d",
          action: "read",
          conflict_type: "t",
          severity: "high",
          status: "resolved",
          detected_at: "a",
          resolved_at: "b",
          conflict_summary: "s",
          grant_id: "g",
          deny_id: "dn",
          remediation: ["x", 3],
          context: { k: 1 },
        },
        null,
      ],
      total: 2,
      page: 3,
      page_size: 10,
    });
    const out = await conflicts.listConflicts({
      severity: "high" as never,
      status: "open" as never,
      resource_type: "document",
      page: 3,
      page_size: 10,
    });
    expect(last()[0]).toBe(
      "/admin/permissions/conflicts?severity=high&status=open&resource_type=document&page=3&page_size=10",
    );
    expect(out).toMatchObject({ total: 2, page: 3, page_size: 10 });
    expect(out.items[0]).toMatchObject({
      id: "c1",
      user_id: "u",
      role_name: "r",
      resource_id: "d",
      severity: "high",
      status: "resolved",
      resolved_at: "b",
      conflict_summary: "s",
      grant_id: "g",
      deny_id: "dn",
      remediation: ["x"],
      context: { k: 1 },
    });
    expect(out.items[1]).toMatchObject({
      id: "",
      severity: "info",
      status: "open",
      user_id: null,
      remediation: [],
      context: {},
    });
  });

  it("uses defaults for empty payloads", async () => {
    apiRequest.mockResolvedValue(null);
    expect(await conflicts.listConflicts()).toEqual({
      items: [],
      total: 0,
      page: 1,
      page_size: 50,
    });
    expect(last()[0]).toBe("/admin/permissions/conflicts");
    apiRequest.mockResolvedValue({ items: "x" });
    expect((await conflicts.listConflicts()).items).toEqual([]);
    apiRequest.mockResolvedValue(undefined);
    expect((await conflicts.getConflict("c/1")).id).toBe("");
    expect(last()[0]).toBe("/admin/permissions/conflicts/c%2F1");
    await conflicts.updateConflictStatus("c/1", {
      status: "resolved",
    } as never);
    expect(last()).toEqual([
      "/admin/permissions/conflicts/c%2F1/status",
      { method: "PATCH", json: { status: "resolved" }, retry: false },
    ]);
  });

  it("normalizes scan results", async () => {
    apiRequest.mockResolvedValue({
      conflicts_detected: 4,
      conflicts_created: 2,
      scan_duration_ms: 12,
      scanned_grants: 5,
      scanned_denies: 6,
      scanned_acl_mappings: 7,
    });
    expect(await conflicts.scanForConflicts()).toEqual({
      conflicts_detected: 4,
      conflicts_created: 2,
      scan_duration_ms: 12,
      scanned_grants: 5,
      scanned_denies: 6,
      scanned_acl_mappings: 7,
    });
    expect(last()).toEqual([
      "/admin/permissions/conflicts/scan",
      { method: "POST", retry: false },
    ]);
    apiRequest.mockResolvedValue("junk");
    expect(await conflicts.scanForConflicts()).toEqual({
      conflicts_detected: 0,
      conflicts_created: 0,
      scan_duration_ms: 0,
      scanned_grants: 0,
      scanned_denies: 0,
      scanned_acl_mappings: 0,
    });
  });

  it("normalizes explain-decision responses", async () => {
    apiRequest.mockResolvedValue({
      decision: "allow",
      matched_rule: "r",
      deny_reason: "why",
      subject_user_id: "u",
      resource_type: "document",
      resource_id: "d",
      action: "read",
      trace: [{ rule: "a", outcome: "fail", detail: "x" }, null],
      remediation: ["fix", 1],
      request_id: "req",
    });
    const out = await conflicts.explainDecision({
      subject_user_id: "u",
      resource_type: "document",
      action: "read",
      resource_id: "d",
    });
    expect(last()[0]).toBe(
      "/admin/permissions/explain-decision?subject_user_id=u&resource_type=document&action=read&resource_id=d",
    );
    expect(out).toMatchObject({
      decision: "allow",
      matched_rule: "r",
      deny_reason: "why",
      resource_id: "d",
      remediation: ["fix"],
      request_id: "req",
    });
    expect(out.trace).toEqual([
      { rule: "a", outcome: "fail", detail: "x" },
      { rule: "", outcome: "pass", detail: null },
    ]);
    apiRequest.mockResolvedValue(null);
    const empty = await conflicts.explainDecision({
      subject_user_id: "u",
      resource_type: "document",
      action: "read",
    });
    expect(last()[0]).not.toContain("resource_id");
    expect(empty).toEqual({
      decision: "deny",
      matched_rule: "",
      deny_reason: null,
      subject_user_id: "",
      resource_type: "",
      resource_id: null,
      action: "",
      trace: [],
      remediation: [],
      request_id: "",
    });
  });
});

describe("connector providers and sync", () => {
  it("lists and reads providers, and checks capabilities", async () => {
    await providers.listProviders();
    expect(last()[0]).toBe("/connectors/providers");
    await providers.getProvider("goo/gle");
    expect(last()[0]).toBe("/connectors/providers/goo%2Fgle");
    const provider = {
      capabilities: { capabilities: ["full_sync"] },
    } as never;
    expect(providers.hasCapability(provider, "full_sync" as never)).toBe(true);
    expect(providers.hasCapability(provider, "webhooks" as never)).toBe(false);
  });

  it("triggers resyncs and manages sync conflicts", async () => {
    await connectorSync.triggerFullResync("c1", "j 1");
    expect(last()).toEqual([
      "/connectors/c1/sync/full?job_id=j%201",
      { method: "POST" },
    ]);
    await connectorSync.triggerFullResync("c1");
    expect(last()[0]).toBe("/connectors/c1/sync/full");
    await connectorSync.listSyncConflicts("c1", "open");
    expect(last()[0]).toBe("/connectors/c1/conflicts?limit=50&status=open");
    await connectorSync.listSyncConflicts("c1", undefined, 5);
    expect(last()[0]).toBe("/connectors/c1/conflicts?limit=5");
    await connectorSync.resolveSyncConflict("c1", "x1", {
      resolution: "keep",
    } as never);
    expect(last()).toEqual([
      "/connectors/c1/conflicts/x1/resolve",
      { method: "POST", json: { resolution: "keep" } },
    ]);
  });
});

describe("errors helpers", () => {
  it("normalizes network errors from Error and non-Error values", () => {
    const fromError = errors.normalizeNetworkError(new Error("boom"));
    expect(fromError).toMatchObject({
      status: 0,
      code: "network_error",
      message: "boom",
      retryable: true,
    });
    expect(errors.normalizeNetworkError("str").message).toBe(
      "Network request failed",
    );
  });

  it("ignores blank backend messages", () => {
    expect(errors.normalizeBackendError({ message: "   " }).message).toBeNull();
  });

  it("builds user-facing messages", () => {
    const withAction = errors.normalizeNetworkError(new Error("x"));
    expect(errors.getApiErrorMessage(withAction)).toBe(
      `${withAction.userMessage} ${withAction.actionMessage}`,
    );
    expect(errors.isApiClientError(withAction)).toBe(true);
    const noAction = new errors.ApiClientError({
      status: 400,
      code: "c",
      message: "m",
      details: null,
      requestId: null,
      userMessage: "Only user message",
      actionMessage: null,
      retryable: false,
    } as never);
    expect(errors.getApiErrorMessage(noAction)).toBe("Only user message");
    expect(errors.getApiErrorMessage(new Error("plain"))).toBe("plain");
    const fallback = errors.getApiErrorMessage(new Error("  "));
    expect(fallback).toBe(errors.getApiErrorMessage("anything"));
    expect(fallback.length).toBeGreaterThan(0);
  });
});

describe("event streams", () => {
  const uuid = "11111111-1111-4111-8111-111111111111";

  it("builds the stream path", () => {
    expect(events.agentRunStreamPath("r/1")).toBe("/agent/runs/r%2F1/stream");
    expect(events.REALTIME_STREAM_PATH).toBe("/events/stream");
  });

  it("sends token, org header, and last event id", async () => {
    sessionContext = { token: "tok", organizationId: uuid };
    const fetchImpl = vi.fn().mockResolvedValue(new Response("ok"));
    const signal = new AbortController().signal;
    await events.openEventStream("/events/stream", {
      fetchImpl,
      lastEventId: "42",
      signal,
    });
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://api.test/v1/events/stream");
    const headers = init.headers as Headers;
    expect(headers.get("Authorization")).toBe("Bearer tok");
    expect(headers.get("X-Organization-ID")).toBe(uuid);
    expect(headers.get("Last-Event-ID")).toBe("42");
    expect(headers.get("Accept")).toBe("text/event-stream");
    expect(init.signal).toBe(signal);
    expect(init.cache).toBe("no-store");
  });

  it("omits the org header for non-UUID orgs with the app auth provider", async () => {
    sessionContext = { token: null, organizationId: "org-slug" };
    const fetchImpl = vi.fn().mockResolvedValue(new Response("ok"));
    await events.openEventStream("/x", { fetchImpl });
    const headers = (fetchImpl.mock.calls[0][1] as RequestInit)
      .headers as Headers;
    expect(headers.has("Authorization")).toBe(false);
    expect(headers.has("X-Organization-ID")).toBe(false);
    expect(headers.has("Last-Event-ID")).toBe(false);
  });

  it("keeps the org header for other auth providers", async () => {
    runtime.authProvider = "clerk";
    sessionContext = { token: null, organizationId: "org_abc" };
    const fetchImpl = vi.fn().mockResolvedValue(new Response("ok"));
    await events.openEventStream("/x", { fetchImpl });
    const headers = (fetchImpl.mock.calls[0][1] as RequestInit)
      .headers as Headers;
    expect(headers.get("X-Organization-ID")).toBe("org_abc");
  });

  it("falls back to the global fetch", async () => {
    const spy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("ok"));
    await events.openEventStream("/x");
    expect(spy).toHaveBeenCalledTimes(1);
    spy.mockRestore();
  });
});
