import { http, HttpResponse, type HttpHandler } from "msw";

import {
  MSW_FIXTURES_API_BASE_URL,
  mockAuditLogs,
  mockBillingContact,
  mockBillingPlanInfo,
  mockBillingPortalSession,
  mockBillingQuotas,
  mockBillingUsageSummary,
  mockChatMessages,
  mockChatQueryResponse,
  mockChatSession,
  mockChatSessions,
  mockChunkingProfilePreview,
  mockChunkingProfiles,
  mockChunkingStrategyCatalog,
  mockDocumentChunks,
  mockDocumentDetail,
  mockDocumentsList,
  mockDocumentStatus,
  mockEvaluationQuestions,
  mockEvaluationRunDetail,
  mockEvaluationRunQueued,
  mockEvaluationSets,
  mockHealth,
  mockIngestionDefaults,
  mockInvoices,
  mockLoginPolicy,
  mockOrganizationProfile,
  mockOrganizationSettings,
  mockPipelineNodeDetail,
  mockPipelineRunGraph,
  mockPipelineRunResolve,
  mockPipelineSteps,
  mockReadinessDegraded,
  mockSecurityAuditEvents,
  mockSecurityPosture,
  mockSecuritySessions,
  mockTeamMemberInviteResponse,
  mockTeamMembers,
  mockTopBarNotifications,
  mockUsageSummary,
  mockUserPreferences,
  mockUserProfile,
} from "@/test/msw/fixtures";
import type { CollectionListItemResponse } from "@/lib/api/collections";
import type {
  DocumentListItemResponse,
  DocumentStatus,
} from "@/lib/api/documents";

type MockApiHandlersOptions = {
  apiBaseUrl?: string;
  healthMode?: "healthy" | "degraded";
};

function parsePaginationParams(requestUrl: string): {
  limit: number;
  offset: number;
} {
  const url = new URL(requestUrl);
  const limit = Math.max(
    1,
    Number.parseInt(url.searchParams.get("limit") ?? "20", 10) || 20,
  );
  const offset = Math.max(
    0,
    Number.parseInt(url.searchParams.get("offset") ?? "0", 10) || 0,
  );
  return { limit, offset };
}

function filterDocumentsByStatus(status: string | null) {
  const requested = status as DocumentStatus | null;
  if (!requested) {
    return mockDocumentsList.items;
  }
  return mockDocumentsList.items.filter((item) => item.status === requested);
}

function pageItems<T>(items: T[], limit: number, offset: number): T[] {
  return items.slice(offset, offset + limit);
}

export function createMockApiHandlers(
  options: MockApiHandlersOptions = {},
): HttpHandler[] {
  const apiBaseUrl = options.apiBaseUrl ?? MSW_FIXTURES_API_BASE_URL;
  const healthResponse =
    options.healthMode === "degraded" ? mockReadinessDegraded : mockHealth;

  return [
    http.get(`${apiBaseUrl}/documents`, ({ request }) => {
      const url = new URL(request.url);
      const { limit, offset } = parsePaginationParams(request.url);
      const statusFilter = url.searchParams.get("status");
      const filtered = filterDocumentsByStatus(statusFilter);
      return HttpResponse.json({
        ...mockDocumentsList,
        items: pageItems(filtered, limit, offset),
        total: filtered.length,
        limit,
        offset,
        status: statusFilter as DocumentStatus | null,
      });
    }),
    http.get(`${apiBaseUrl}/documents/:documentId`, () =>
      HttpResponse.json(mockDocumentDetail),
    ),
    http.get(`${apiBaseUrl}/documents/:documentId/status`, () =>
      HttpResponse.json(mockDocumentStatus),
    ),
    http.get(`${apiBaseUrl}/documents/:documentId/chunks`, ({ request }) => {
      const { limit, offset } = parsePaginationParams(request.url);
      return HttpResponse.json({
        ...mockDocumentChunks,
        items: pageItems(mockDocumentChunks.items, limit, offset),
        total: mockDocumentChunks.items.length,
        limit,
        offset,
      });
    }),
    http.get(`${apiBaseUrl}/admin/chunking-profiles/strategies`, () =>
      HttpResponse.json(mockChunkingStrategyCatalog),
    ),
    http.get(`${apiBaseUrl}/admin/chunking-profiles`, () =>
      HttpResponse.json(mockChunkingProfiles),
    ),
    http.post(`${apiBaseUrl}/admin/chunking-profiles/preview`, () =>
      HttpResponse.json(mockChunkingProfilePreview),
    ),
    http.post(`${apiBaseUrl}/documents/upload`, () =>
      HttpResponse.json(
        {
          document_id: "doc-uploaded-1",
          filename: "Uploaded.pdf",
          status: "uploaded",
          queue_status: "queued",
          checksum: "sha256:uploaded",
          message: "Document uploaded and queued for processing.",
        },
        { status: 201 },
      ),
    ),
    http.get(`${apiBaseUrl}/chat/sessions`, ({ request }) => {
      const { limit, offset } = parsePaginationParams(request.url);
      return HttpResponse.json({
        ...mockChatSessions,
        items: pageItems(mockChatSessions.items, limit, offset),
        total: mockChatSessions.items.length,
        limit,
        offset,
      });
    }),
    http.post(`${apiBaseUrl}/chat/sessions`, () =>
      HttpResponse.json(mockChatSession, { status: 201 }),
    ),
    http.get(
      `${apiBaseUrl}/chat/sessions/:sessionId/messages`,
      ({ request }) => {
        const { limit, offset } = parsePaginationParams(request.url);
        return HttpResponse.json({
          ...mockChatMessages,
          items: pageItems(mockChatMessages.items, limit, offset),
          total: mockChatMessages.items.length,
          limit,
          offset,
        });
      },
    ),
    http.post(`${apiBaseUrl}/chat`, () =>
      HttpResponse.json(mockChatQueryResponse),
    ),
    http.post("*/chat/ws-ticket", () =>
      HttpResponse.json(
        { ticket: "msw-ws-ticket", expires_in: 30 },
        { headers: { "Cache-Control": "no-store" } },
      ),
    ),
    http.get(`${apiBaseUrl}/evaluation-sets`, ({ request }) => {
      const { limit, offset } = parsePaginationParams(request.url);
      return HttpResponse.json({
        ...mockEvaluationSets,
        items: pageItems(mockEvaluationSets.items, limit, offset),
        total: mockEvaluationSets.items.length,
        limit,
        offset,
      });
    }),
    http.post(`${apiBaseUrl}/evaluation-sets`, () =>
      HttpResponse.json(mockEvaluationSets.items[0], { status: 201 }),
    ),
    http.get(
      `${apiBaseUrl}/evaluation-sets/:evaluationSetId/questions`,
      ({ request }) => {
        const { limit, offset } = parsePaginationParams(request.url);
        return HttpResponse.json({
          ...mockEvaluationQuestions,
          items: pageItems(mockEvaluationQuestions.items, limit, offset),
          total: mockEvaluationQuestions.items.length,
          limit,
          offset,
        });
      },
    ),
    http.post(`${apiBaseUrl}/evaluation-sets/:evaluationSetId/questions`, () =>
      HttpResponse.json(mockEvaluationQuestions.items[0], { status: 201 }),
    ),
    http.post(`${apiBaseUrl}/evaluations/run`, () =>
      HttpResponse.json(mockEvaluationRunQueued, { status: 202 }),
    ),
    http.get(`${apiBaseUrl}/evaluations/runs/:evaluationRunId`, () =>
      HttpResponse.json(mockEvaluationRunDetail),
    ),
    http.get(`${apiBaseUrl}/pipeline/steps`, () =>
      HttpResponse.json(mockPipelineSteps),
    ),
    http.get(`${apiBaseUrl}/pipeline/runs/resolve`, () =>
      HttpResponse.json(mockPipelineRunResolve),
    ),
    http.get(`${apiBaseUrl}/pipeline/runs/:runId`, () =>
      HttpResponse.json(mockPipelineRunGraph),
    ),
    http.get(`${apiBaseUrl}/pipeline/runs/:runId/nodes/:nodeId`, () =>
      HttpResponse.json(mockPipelineNodeDetail),
    ),
    http.get(`${apiBaseUrl}/health`, () => HttpResponse.json(healthResponse)),
    http.get(`${apiBaseUrl}/ready`, () => HttpResponse.json(healthResponse)),
    http.get(`${apiBaseUrl}/admin/usage`, () =>
      HttpResponse.json(mockUsageSummary),
    ),
    http.get(`${apiBaseUrl}/admin/audit-logs`, ({ request }) => {
      const { limit, offset } = parsePaginationParams(request.url);
      return HttpResponse.json({
        ...mockAuditLogs,
        items: pageItems(mockAuditLogs.items, limit, offset),
        total: mockAuditLogs.items.length,
        limit,
        offset,
      });
    }),
    http.get(`${apiBaseUrl}/notifications`, () =>
      HttpResponse.json(mockTopBarNotifications),
    ),

    // ── Settings: Profile ────────────────────────────────────────────────────
    http.get(`${apiBaseUrl}/me`, () => HttpResponse.json(mockUserProfile)),
    http.patch(`${apiBaseUrl}/me`, () => HttpResponse.json(mockUserProfile)),
    http.get(`${apiBaseUrl}/me/preferences`, () =>
      HttpResponse.json(mockUserPreferences),
    ),
    http.patch(`${apiBaseUrl}/me/preferences`, () =>
      HttpResponse.json(mockUserPreferences),
    ),
    http.post(
      `${apiBaseUrl}/me/sign-out-all`,
      () => new HttpResponse(null, { status: 204 }),
    ),
    http.delete(
      `${apiBaseUrl}/me`,
      () => new HttpResponse(null, { status: 204 }),
    ),

    // ── Settings: Security ───────────────────────────────────────────────────
    http.get(`${apiBaseUrl}/security/sessions`, () =>
      HttpResponse.json({ items: mockSecuritySessions }),
    ),
    http.delete(
      `${apiBaseUrl}/security/sessions/:sessionId`,
      () => new HttpResponse(null, { status: 204 }),
    ),
    http.post(`${apiBaseUrl}/security/sessions/revoke-all`, () =>
      HttpResponse.json({ revoked_count: 1 }),
    ),
    http.get(`${apiBaseUrl}/security/login-policy`, () =>
      HttpResponse.json(mockLoginPolicy),
    ),
    http.patch(`${apiBaseUrl}/security/login-policy`, () =>
      HttpResponse.json(mockLoginPolicy),
    ),
    http.get(`${apiBaseUrl}/security/posture`, () =>
      HttpResponse.json(mockSecurityPosture),
    ),
    http.get(`${apiBaseUrl}/security/audit-events`, () =>
      HttpResponse.json({ items: mockSecurityAuditEvents }),
    ),

    // ── Settings: Organization ───────────────────────────────────────────────
    http.get(`${apiBaseUrl}/organization`, () =>
      HttpResponse.json(mockOrganizationProfile),
    ),
    http.patch(`${apiBaseUrl}/organization`, () =>
      HttpResponse.json(mockOrganizationProfile),
    ),
    http.get(`${apiBaseUrl}/organization/settings`, () =>
      HttpResponse.json(mockOrganizationSettings),
    ),
    http.patch(`${apiBaseUrl}/organization/settings`, () =>
      HttpResponse.json(mockOrganizationSettings),
    ),
    http.get(`${apiBaseUrl}/organization/ingestion`, () =>
      HttpResponse.json(mockIngestionDefaults),
    ),
    http.patch(`${apiBaseUrl}/organization/ingestion`, () =>
      HttpResponse.json(mockIngestionDefaults),
    ),

    // ── Settings: Billing ────────────────────────────────────────────────────
    http.get(`${apiBaseUrl}/billing/plan`, () =>
      HttpResponse.json(mockBillingPlanInfo),
    ),
    http.get(`${apiBaseUrl}/billing/usage`, () =>
      HttpResponse.json(mockBillingUsageSummary),
    ),
    http.get(`${apiBaseUrl}/billing/quotas`, () =>
      HttpResponse.json(mockBillingQuotas),
    ),
    http.get(`${apiBaseUrl}/billing/invoices`, () =>
      HttpResponse.json(mockInvoices),
    ),
    http.get(`${apiBaseUrl}/billing/contact`, () =>
      HttpResponse.json(mockBillingContact),
    ),
    http.patch(`${apiBaseUrl}/billing/contact`, () =>
      HttpResponse.json(mockBillingContact),
    ),
    http.post(`${apiBaseUrl}/billing/portal-session`, () =>
      HttpResponse.json(mockBillingPortalSession, { status: 201 }),
    ),

    // ── Settings: Team ───────────────────────────────────────────────────────
    http.get(`${apiBaseUrl}/team/members`, ({ request }) => {
      const { limit, offset } = parsePaginationParams(request.url);
      return HttpResponse.json({
        ...mockTeamMembers,
        items: pageItems(mockTeamMembers.items, limit, offset),
        total: mockTeamMembers.items.length,
        limit,
        offset,
      });
    }),
    http.post(`${apiBaseUrl}/team/members/invite`, () =>
      HttpResponse.json(mockTeamMemberInviteResponse, { status: 201 }),
    ),
    http.patch(`${apiBaseUrl}/team/members/:memberId/role`, () =>
      HttpResponse.json(mockTeamMembers.items[1]),
    ),
    http.delete(`${apiBaseUrl}/team/members/:memberId`, () =>
      HttpResponse.json({ removed: true }),
    ),
  ];
}

// ── Two-page list fixtures (R07-06) ─────────────────────────────────────────

/** `count` indexed documents named `paged-<n>.pdf`, newest first. */
export function makePagedDocuments(count: number): DocumentListItemResponse[] {
  return Array.from({ length: count }, (_, index) => ({
    document_id: `paged-doc-${index + 1}`,
    filename: `paged-${index + 1}.pdf`,
    file_type: "pdf",
    status: "indexed",
    page_count: 1,
    chunk_count: 2,
    error_message: null,
    error_details: null,
    created_at: "2026-05-14T00:00:00Z",
    updated_at: "2026-05-15T00:00:00Z",
  }));
}

/** `count` org-wide collections named `Collection <n>`. */
export function makePagedCollections(
  count: number,
): CollectionListItemResponse[] {
  return Array.from({ length: count }, (_, index) => ({
    collection_id: `paged-col-${index + 1}`,
    name: `Collection ${index + 1}`,
    description: null,
    owner_id: "user-1",
    owner_email: "admin@example.com",
    document_count: 1,
    indexed_count: 1,
    access_policy: "org_wide",
    is_dynamic: false,
    created_at: "2026-05-14T00:00:00Z",
    updated_at: "2026-05-14T00:00:00Z",
  })) as CollectionListItemResponse[];
}

const MSW_CURSOR_PREFIX = "msw-offset:";

/**
 * Paged list handlers: `/documents` returns keyset cursor pages for
 * `sort_by=created_at` (`total` on the first page or with `include_total`) and
 * offset pages otherwise; `/collections` returns offset pages with `total` and
 * honours `search`. Both lists also accept the deprecated aliases
 * `filename_query` and `name_query` (the server keeps them in 1.0.0), and
 * every request is recorded in `requests`, so a test can tell which name the
 * client sent.
 */
export function createPagedListHandlers({
  apiBaseUrl = MSW_FIXTURES_API_BASE_URL,
  documents = makePagedDocuments(30),
  collections = makePagedCollections(30),
  requests = [],
}: {
  apiBaseUrl?: string;
  documents?: DocumentListItemResponse[];
  collections?: CollectionListItemResponse[];
  requests?: URL[];
} = {}): HttpHandler[] {
  return [
    http.get(`${apiBaseUrl}/documents`, ({ request }) => {
      const url = new URL(request.url);
      requests.push(url);
      const { limit } = parsePaginationParams(request.url);
      const sortBy = url.searchParams.get("sort_by") ?? "created_at";
      const query = (
        url.searchParams.get("search") ?? url.searchParams.get("filename_query")
      )?.toLowerCase();
      const matching = query
        ? documents.filter((doc) => doc.filename.toLowerCase().includes(query))
        : documents;
      const cursor = url.searchParams.get("cursor");
      const offset = cursor
        ? Number.parseInt(cursor.slice(MSW_CURSOR_PREFIX.length), 10)
        : parsePaginationParams(request.url).offset;
      const items = pageItems(matching, limit, offset);
      const hasMore = offset + limit < matching.length;
      const cursorMode = sortBy === "created_at";
      const withTotal =
        !cursor || url.searchParams.get("include_total") === "true";
      return HttpResponse.json({
        items,
        total: cursorMode && !withTotal ? null : matching.length,
        limit,
        offset: cursorMode ? 0 : offset,
        next_cursor:
          cursorMode && hasMore
            ? `${MSW_CURSOR_PREFIX}${offset + limit}`
            : null,
        status: null,
        sort_by: sortBy,
        sort_order: url.searchParams.get("sort_order") ?? "desc",
      });
    }),
    http.get(`${apiBaseUrl}/collections`, ({ request }) => {
      const url = new URL(request.url);
      requests.push(url);
      const { limit, offset } = parsePaginationParams(request.url);
      const query = (
        url.searchParams.get("search") ?? url.searchParams.get("name_query")
      )?.toLowerCase();
      const matching = query
        ? collections.filter((col) => col.name.toLowerCase().includes(query))
        : collections;
      return HttpResponse.json({
        items: pageItems(matching, limit, offset),
        total: matching.length,
        limit,
        offset,
      });
    }),
  ];
}
