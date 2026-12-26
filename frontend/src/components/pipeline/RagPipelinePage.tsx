"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";

import { ContextualHelpLink } from "@/components/help/ContextualHelpLink";
import dynamic from "next/dynamic";
import type { Node } from "@xyflow/react";

import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { EmptyState } from "@/components/states/EmptyState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import {
  parsePipelineExplorerQuery,
  type PipelineExplorerQueryContext,
} from "@/lib/pipeline-links";
import {
  fallbackChatPipelineGraph,
  fallbackNodeDetail,
  fallbackEvaluationPipelineGraph,
  fallbackPipelineGraph,
  fetchPipelineNodeDetail,
  resolvePipelineRun,
  fetchPipelineRunGraph,
  type PipelineNode,
  type PipelineNodeDetailResponse,
  type PipelineNodeStatus,
  type PipelineRunGraphResponse,
} from "@/lib/pipeline";

// @xyflow/react loads on demand (R07-03).
const PipelineFlowCanvas = dynamic(
  () =>
    import("@/components/pipeline/PipelineFlowCanvas").then(
      (module) => module.PipelineFlowCanvas,
    ),
  {
    ssr: false,
    loading: () => (
      <div className="h-full w-full p-6">
        <SkeletonBlock rows={8} className="h-full" />
      </div>
    ),
  },
);

type RunTypeFilter =
  | "all"
  | "document.process"
  | "chat.answer"
  | "evaluation.run";

function toRunTypeFilter(context: PipelineExplorerQueryContext): RunTypeFilter {
  return context.runType ?? "all";
}

const RUN_TYPE_FILTER_OPTIONS: RunTypeFilter[] = [
  "all",
  "document.process",
  "chat.answer",
  "evaluation.run",
];

const SECTION_ORDER: PipelineNode["section"][] = [
  "ingestion",
  "query",
  "evaluation",
];
const NODE_STATUS_VALUES: PipelineNodeStatus[] = [
  "pending",
  "running",
  "completed",
  "failed",
  "skipped",
];

function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object"
    ? (value as Record<string, unknown>)
    : {};
}

function asNonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0
    ? value.trim()
    : null;
}

function normalizeRunType(value: unknown): RunTypeFilter | null {
  return value === "document.process" ||
    value === "chat.answer" ||
    value === "evaluation.run" ||
    value === "all"
    ? value
    : null;
}

function normalizeNodeStatus(value: unknown): PipelineNodeStatus {
  return NODE_STATUS_VALUES.includes(value as PipelineNodeStatus)
    ? (value as PipelineNodeStatus)
    : "pending";
}

function normalizeNodeSection(value: unknown): PipelineNode["section"] {
  return SECTION_ORDER.includes(value as PipelineNode["section"])
    ? (value as PipelineNode["section"])
    : "query";
}

function normalizePipelineNode(rawNode: unknown, index: number): PipelineNode {
  const node = asObject(rawNode);
  const fallbackId = `node-${index + 1}`;
  const id = asNonEmptyString(node.id) ?? fallbackId;
  const label = asNonEmptyString(node.label) ?? id.replaceAll("-", " ");
  const description = asNonEmptyString(node.description);
  const status = normalizeNodeStatus(node.status);
  const section = normalizeNodeSection(node.section);
  const startedAt = asNonEmptyString(node.started_at);
  const completedAt = asNonEmptyString(node.completed_at);
  const durationMs =
    typeof node.duration_ms === "number" && Number.isFinite(node.duration_ms)
      ? node.duration_ms
      : null;
  const metrics = asObject(node.metrics);

  return {
    id,
    label,
    description: description ?? null,
    status,
    section,
    started_at: startedAt,
    completed_at: completedAt,
    duration_ms: durationMs,
    metrics,
  };
}

function normalizePipelineGraph(
  rawGraph: PipelineRunGraphResponse | unknown,
): PipelineRunGraphResponse {
  const graph = asObject(rawGraph);
  const nodesSource = Array.isArray(graph.nodes) ? graph.nodes : [];
  const nodes = nodesSource.map((node, index) =>
    normalizePipelineNode(node, index),
  );
  const nodeIds = new Set(nodes.map((node) => node.id));
  const edgesSource = Array.isArray(graph.edges) ? graph.edges : [];
  const edges: PipelineRunGraphResponse["edges"] = [];

  for (let index = 0; index < edgesSource.length; index += 1) {
    const edge = asObject(edgesSource[index]);
    const source = asNonEmptyString(edge.source);
    const target = asNonEmptyString(edge.target);
    if (!source || !target) {
      continue;
    }
    if (!nodeIds.has(source) || !nodeIds.has(target)) {
      continue;
    }
    const edgeId = asNonEmptyString(edge.id) ?? `edge-${index + 1}`;
    edges.push({
      id: edgeId,
      source,
      target,
    });
  }

  return {
    pipeline_run_id: asNonEmptyString(graph.pipeline_run_id) ?? "sample-run",
    pipeline_type: normalizeRunType(graph.pipeline_type) ?? "document.process",
    status: asNonEmptyString(graph.status) ?? "unknown",
    nodes,
    edges,
  };
}

function normalizeNodeDetailPayload(
  rawDetail: PipelineNodeDetailResponse | unknown,
  fallbackNode: PipelineNode,
  fallbackDescription: string,
): PipelineNodeDetailResponse {
  const detail = asObject(rawDetail);
  const base = deriveNodeDetail(fallbackNode, fallbackDescription);

  return {
    node_id: asNonEmptyString(detail.node_id) ?? base.node_id,
    title: asNonEmptyString(detail.title) ?? base.title,
    description: asNonEmptyString(detail.description) ?? base.description,
    status: normalizeNodeStatus(detail.status ?? base.status),
    inputs: asObject(detail.inputs),
    outputs: asObject(detail.outputs),
    config: asObject(detail.config),
    logs: Array.isArray(detail.logs)
      ? detail.logs.map((line) => String(line))
      : [],
    error_message: asNonEmptyString(detail.error_message),
    error_details: asObject(detail.error_details),
    metrics: asObject(detail.metrics),
    started_at: asNonEmptyString(detail.started_at),
    completed_at: asNonEmptyString(detail.completed_at),
    duration_ms:
      typeof detail.duration_ms === "number" &&
      Number.isFinite(detail.duration_ms)
        ? detail.duration_ms
        : null,
  };
}

function fallbackGraphByFilter(
  runTypeFilter: RunTypeFilter,
): PipelineRunGraphResponse {
  if (runTypeFilter === "chat.answer") {
    return fallbackChatPipelineGraph;
  }
  if (runTypeFilter === "evaluation.run") {
    return fallbackEvaluationPipelineGraph;
  }
  return fallbackPipelineGraph;
}

export type FlowNodeData = {
  label: string;
  description: string;
  duration: string;
  status: PipelineNodeStatus;
  section: PipelineNode["section"];
};

export type FlowNode = Node<FlowNodeData, "pipelineNode">;

const sectionX: Record<PipelineNode["section"], number> = {
  ingestion: 40,
  query: 420,
  evaluation: 800,
};

function stringifyValue(value: unknown): string {
  if (value == null) {
    return "-";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

function formatDuration(durationMs: number | null | undefined): string {
  if (durationMs == null) {
    return "-";
  }
  return `${durationMs.toLocaleString()} ms`;
}

function deriveNodeDetail(
  node: PipelineNode,
  fallbackDescription: string,
): PipelineNodeDetailResponse {
  return {
    ...fallbackNodeDetail,
    node_id: node.id,
    title: node.label,
    description: node.description ?? fallbackDescription,
    status: node.status,
    metrics: {
      ...node.metrics,
      duration_ms: node.duration_ms ?? null,
    },
    duration_ms: node.duration_ms ?? null,
    started_at: node.started_at ?? null,
    completed_at: node.completed_at ?? null,
  };
}

function matchesDocumentFilter(node: PipelineNode, filter: string): boolean {
  const normalized = filter.trim().toLowerCase();
  if (!normalized) {
    return true;
  }

  const searchable = [
    node.id,
    node.label,
    node.description ?? "",
    JSON.stringify(node.metrics),
  ]
    .join(" ")
    .toLowerCase();

  return searchable.includes(normalized);
}

function buildFlowNodes(
  nodes: PipelineNode[],
  selectedNodeId: string,
  fallbackDescription: string,
): FlowNode[] {
  const grouped = {
    ingestion: [] as PipelineNode[],
    query: [] as PipelineNode[],
    evaluation: [] as PipelineNode[],
  };

  for (const node of nodes) {
    grouped[node.section].push(node);
  }

  return (Object.keys(grouped) as PipelineNode["section"][]).flatMap(
    (section) =>
      grouped[section].map((node, index) => ({
        id: node.id,
        type: "pipelineNode",
        position: {
          x: sectionX[section],
          y: 56 + index * 158,
        },
        selected: node.id === selectedNodeId,
        data: {
          label: node.label,
          description: node.description ?? fallbackDescription,
          duration: formatDuration(node.duration_ms),
          status: node.status,
          section,
        },
      })),
  );
}

export function RagPipelinePage() {
  const t = useTranslations("pipeline");
  const searchParams = useSearchParams();
  const deepLinkContext = useMemo(
    () => parsePipelineExplorerQuery(searchParams),
    [searchParams],
  );
  const deepLinkSignatureRef = useRef<string | null>(null);
  const mountedRef = useRef(false);

  const [runId, setRunId] = useState("");
  const [runTypeFilter, setRunTypeFilter] = useState<RunTypeFilter>("all");
  const [documentFilter, setDocumentFilter] = useState("");

  const [graph, setGraph] = useState<PipelineRunGraphResponse>(
    fallbackPipelineGraph,
  );
  const [selectedNodeId, setSelectedNodeId] = useState<string>(
    fallbackPipelineGraph.nodes[0]!.id,
  );
  const [nodeDetail, setNodeDetail] =
    useState<PipelineNodeDetailResponse>(fallbackNodeDetail);
  const [loadingGraph, setLoadingGraph] = useState(false);
  const [loadingNode, setLoadingNode] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(
    t("messages.sampleGraph"),
  );
  const [forbiddenState, setForbiddenState] = useState<{
    description: string;
    requestId: string | null;
  } | null>(null);

  const nodeLookup = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node])),
    [graph.nodes],
  );
  const runTypeMismatch =
    runTypeFilter !== "all" &&
    normalizeRunType(graph.pipeline_type) !== runTypeFilter;
  const filteredNodes = useMemo(
    () =>
      runTypeMismatch
        ? []
        : graph.nodes.filter((node) =>
            matchesDocumentFilter(node, documentFilter),
          ),
    [graph.nodes, documentFilter, runTypeMismatch],
  );
  const filteredNodeIds = useMemo(
    () => new Set(filteredNodes.map((node) => node.id)),
    [filteredNodes],
  );
  const filteredEdges = useMemo(
    () =>
      graph.edges.filter(
        (edge) =>
          filteredNodeIds.has(edge.source) && filteredNodeIds.has(edge.target),
      ),
    [graph.edges, filteredNodeIds],
  );
  const effectiveSelectedNodeId = useMemo(() => {
    if (filteredNodes.some((node) => node.id === selectedNodeId)) {
      return selectedNodeId;
    }
    return filteredNodes[0]?.id ?? "";
  }, [filteredNodes, selectedNodeId]);
  const displayedNodeDetail = useMemo(() => {
    const selectedNode = filteredNodes.find(
      (node) => node.id === effectiveSelectedNodeId,
    );
    if (!selectedNode) {
      return nodeDetail;
    }
    if (selectedNode.id !== nodeDetail.node_id) {
      return deriveNodeDetail(selectedNode, t("node.fallbackDescription"));
    }
    return nodeDetail;
  }, [effectiveSelectedNodeId, filteredNodes, nodeDetail, t]);

  const flowNodes = useMemo(
    () =>
      buildFlowNodes(
        filteredNodes,
        effectiveSelectedNodeId,
        t("node.executionNode"),
      ),
    [effectiveSelectedNodeId, filteredNodes, t],
  );

  const runLabel = runId.trim() ? runId.trim() : graph.pipeline_run_id;
  const deepLinkDetails = useMemo(() => {
    const details: string[] = [];
    if (deepLinkContext.documentId) {
      details.push(t("deepLink.document", { id: deepLinkContext.documentId }));
    }
    if (deepLinkContext.chatMessageId) {
      details.push(
        t("deepLink.chatMessage", { id: deepLinkContext.chatMessageId }),
      );
    }
    if (deepLinkContext.evaluationRunId) {
      details.push(
        t("deepLink.evaluationRun", { id: deepLinkContext.evaluationRunId }),
      );
    }
    return details;
  }, [
    deepLinkContext.chatMessageId,
    deepLinkContext.documentId,
    deepLinkContext.evaluationRunId,
    t,
  ]);

  const loadGraph = useCallback(
    async (runIdOverride?: string) => {
      const effectiveRunId = (runIdOverride ?? runId).trim();
      const currentFallbackGraph = fallbackGraphByFilter(runTypeFilter);
      if (!effectiveRunId) {
        setGraph(currentFallbackGraph);
        // The sample graphs are static and never empty.
        const firstNode = currentFallbackGraph.nodes[0]!;
        setSelectedNodeId(firstNode.id);
        setNodeDetail(
          deriveNodeDetail(firstNode, t("node.fallbackDescription")),
        );
        setForbiddenState(null);
        setErrorText(t("messages.sampleGraph"));
        return;
      }

      setLoadingGraph(true);
      setForbiddenState(null);
      setErrorText(null);
      try {
        const loaded = normalizePipelineGraph(
          await fetchPipelineRunGraph(effectiveRunId),
        );
        setGraph(loaded);
        const firstNode = loaded.nodes[0];
        if (firstNode) {
          setSelectedNodeId(firstNode.id);
          setNodeDetail(
            deriveNodeDetail(firstNode, t("node.fallbackDescription")),
          );
        }
      } catch (error) {
        setGraph(currentFallbackGraph);
        const firstNode = currentFallbackGraph.nodes[0]!;
        setSelectedNodeId(firstNode.id);
        setNodeDetail(
          deriveNodeDetail(firstNode, t("node.fallbackDescription")),
        );

        if (isForbiddenError(error)) {
          setForbiddenState({
            description: t("errors.runForbidden"),
            requestId: extractRequestIdFromError(error),
          });
        } else if (isApiClientError(error) && error.status === 401) {
          setErrorText(getApiErrorMessage(error));
        } else {
          setErrorText(t("errors.graphFallback"));
        }
      } finally {
        setLoadingGraph(false);
      }
    },
    [runId, runTypeFilter, t],
  );

  const applySampleGraph = useCallback(
    (filter: RunTypeFilter, showDefaultMessage: boolean) => {
      const sampleGraph = fallbackGraphByFilter(filter);
      setGraph(sampleGraph);
      const firstNode = sampleGraph.nodes[0]!;
      setSelectedNodeId(firstNode.id);
      setNodeDetail(deriveNodeDetail(firstNode, t("node.fallbackDescription")));
      if (showDefaultMessage) {
        setErrorText(t("messages.sampleGraph"));
      }
    },
    [t],
  );

  const applyDeepLinkResolvedRun = useCallback(
    (nextRunType: RunTypeFilter, nextRunId: string) => {
      setRunTypeFilter(nextRunType);
      setForbiddenState(null);
      setRunId(nextRunId);
    },
    [],
  );

  const beginDeepLinkResolution = useCallback(() => {
    setRunId("");
    setErrorText(t("messages.resolving"));
  }, [t]);

  async function selectNode(node: PipelineNode) {
    setSelectedNodeId(node.id);
    setNodeDetail(deriveNodeDetail(node, t("node.fallbackDescription")));

    const effectiveRunId = runId.trim();
    if (!effectiveRunId) {
      return;
    }

    setLoadingNode(true);
    try {
      const detail = await fetchPipelineNodeDetail(effectiveRunId, node.id);
      setNodeDetail(
        normalizeNodeDetailPayload(detail, node, t("node.fallbackDescription")),
      );
      setForbiddenState(null);
      setErrorText(null);
    } catch (error) {
      setNodeDetail(deriveNodeDetail(node, t("node.fallbackDescription")));
      if (isForbiddenError(error)) {
        setForbiddenState({
          description: t("errors.nodeForbidden"),
          requestId: extractRequestIdFromError(error),
        });
      } else if (isApiClientError(error) && error.status === 401) {
        setErrorText(getApiErrorMessage(error));
      } else {
        setErrorText(t("errors.nodeFallback"));
      }
    } finally {
      setLoadingNode(false);
    }
  }

  function refreshGraph() {
    void loadGraph();
  }

  useEffect(() => {
    if (runId.trim()) {
      return;
    }
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) {
        return;
      }
      applySampleGraph(runTypeFilter, !deepLinkContext.hasContext);
    });
    return () => {
      cancelled = true;
    };
  }, [applySampleGraph, deepLinkContext.hasContext, runId, runTypeFilter]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    const signature = JSON.stringify({
      runId: deepLinkContext.runId,
      runType: deepLinkContext.runType,
      documentId: deepLinkContext.documentId,
      chatMessageId: deepLinkContext.chatMessageId,
      evaluationRunId: deepLinkContext.evaluationRunId,
    });
    if (deepLinkSignatureRef.current === signature) {
      return;
    }
    deepLinkSignatureRef.current = signature;

    const nextRunType = toRunTypeFilter(deepLinkContext);

    if (deepLinkContext.runId) {
      queueMicrotask(() => {
        applyDeepLinkResolvedRun(nextRunType, deepLinkContext.runId as string);
        void loadGraph(deepLinkContext.runId as string);
      });
      return;
    }

    if (!deepLinkContext.hasContext) {
      return;
    }

    queueMicrotask(() => {
      applyDeepLinkResolvedRun(nextRunType, "");
      beginDeepLinkResolution();
    });

    // Not an effect cleanup: applying the link's run type recreates loadGraph and
    // re-runs this effect, which must not drop the resolution in flight.
    const isStale = () =>
      !mountedRef.current || deepLinkSignatureRef.current !== signature;
    void (async () => {
      try {
        const resolved = await resolvePipelineRun({
          run_type: deepLinkContext.runType,
          document_id: deepLinkContext.documentId,
          chat_message_id: deepLinkContext.chatMessageId,
          evaluation_run_id: deepLinkContext.evaluationRunId,
        });
        if (isStale()) {
          return;
        }
        applyDeepLinkResolvedRun(
          normalizeRunType(resolved.pipeline_type) ?? nextRunType,
          resolved.pipeline_run_id,
        );
        await loadGraph(resolved.pipeline_run_id);
      } catch (error) {
        if (isStale()) {
          return;
        }
        if (isForbiddenError(error)) {
          setForbiddenState({
            description: t("errors.runForbidden"),
            requestId: extractRequestIdFromError(error),
          });
          setErrorText(null);
          return;
        }
        if (isApiClientError(error) && error.status === 401) {
          setErrorText(getApiErrorMessage(error));
          return;
        }
        if (isApiClientError(error) && error.status === 404) {
          setErrorText(t("errors.runNotFound"));
          return;
        }
        setErrorText(t("errors.resolveFailed"));
      }
    })();
  }, [
    applyDeepLinkResolvedRun,
    beginDeepLinkResolution,
    deepLinkContext,
    loadGraph,
    t,
  ]);

  return (
    <div className="flex h-[calc(100vh-85px)] min-h-[700px] flex-col lg:flex-row">
      <section className="border-app-border bg-app-surface relative flex-1 overflow-hidden border-b lg:border-r lg:border-b-0">
        <div
          className="absolute inset-0 opacity-25"
          style={{
            backgroundImage:
              "radial-gradient(circle, #cbc8dd 1px, transparent 1px)",
            backgroundSize: "26px 26px",
          }}
        />

        <div className="relative z-10 flex h-full flex-col">
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void loadGraph();
            }}
            className="border-app-border flex flex-wrap items-center gap-2 border-b bg-white/95 px-4 py-3 lg:flex-nowrap"
          >
            <input
              value={runId}
              onChange={(event) => setRunId(event.target.value)}
              placeholder={t("filters.runId")}
              className="border-app-border ring-app-accent/20 h-10 min-w-[180px] flex-1 rounded-lg border px-3 text-sm outline-none focus:ring"
            />
            <select
              value={runTypeFilter}
              onChange={(event) =>
                setRunTypeFilter(event.target.value as RunTypeFilter)
              }
              className="border-app-border ring-app-accent/20 h-10 min-w-[142px] rounded-lg border px-3 text-sm outline-none focus:ring"
            >
              {RUN_TYPE_FILTER_OPTIONS.map((option) => (
                <option key={option} value={option}>
                  {t(`runTypes.${option}`)}
                </option>
              ))}
            </select>
            <input
              value={documentFilter}
              onChange={(event) => setDocumentFilter(event.target.value)}
              placeholder={t("filters.document")}
              className="border-app-border ring-app-accent/20 h-10 min-w-[150px] flex-1 rounded-lg border px-3 text-sm outline-none focus:ring"
            />
            <div className="ml-auto flex shrink-0 gap-2">
              <button
                type="submit"
                disabled={loadingGraph}
                className="bg-app-accent hover:bg-app-accent-hover text-app-on-accent h-10 rounded-lg px-5 text-sm font-semibold whitespace-nowrap transition disabled:opacity-60"
              >
                {loadingGraph ? t("loading") : t("loadRun")}
              </button>
              <button
                type="button"
                onClick={refreshGraph}
                disabled={loadingGraph}
                className="border-app-border text-app-accent hover:bg-app-subtle bg-app-surface h-10 rounded-lg border px-4 text-sm font-semibold whitespace-nowrap transition disabled:opacity-60"
              >
                {t("refresh")}
              </button>
            </div>
          </form>

          <div className="border-app-border bg-app-subtle text-app-ink-muted flex flex-wrap items-center gap-3 border-b px-4 py-2 text-xs font-semibold tracking-wide uppercase">
            <span>
              {t("run")}: {runLabel}
            </span>
            <span>
              {t("type")}: {graph.pipeline_type}
            </span>
            <span>
              {t("status")}: {graph.status}
            </span>
            <ContextualHelpLink
              topic="rag-pipeline"
              className="ml-auto normal-case"
            />
          </div>

          {deepLinkDetails.length > 0 ? (
            <div className="border-app-border bg-app-subtle text-app-ink-muted flex flex-wrap items-center gap-2 border-b px-4 py-2 text-xs">
              {deepLinkDetails.map((detail) => (
                <span
                  key={detail}
                  className="border-app-border bg-app-surface rounded border px-2 py-1 font-medium"
                >
                  {detail}
                </span>
              ))}
            </div>
          ) : null}

          {forbiddenState ? (
            <div className="border-app-border bg-app-subtle border-b p-3">
              <ForbiddenState
                compact
                title={t("errors.actionBlocked")}
                description={forbiddenState.description}
                requestId={forbiddenState.requestId}
              />
            </div>
          ) : null}

          {errorText ? (
            <div className="border-app-border bg-app-subtle text-app-accent border-b px-4 py-2 text-sm">
              {errorText}
            </div>
          ) : null}

          <div className="relative min-h-0 flex-1">
            {runTypeMismatch ? (
              <div className="p-6">
                <EmptyState
                  title={t("empty.filteredTitle")}
                  description={t("empty.filteredDescription", {
                    type: graph.pipeline_type,
                  })}
                />
              </div>
            ) : flowNodes.length === 0 ? (
              <div className="p-6">
                <EmptyState title={t("empty.noNodes")} />
              </div>
            ) : (
              <PipelineFlowCanvas
                nodes={flowNodes}
                graphNodes={filteredNodes}
                graphEdges={filteredEdges}
                onNodeSelect={(nodeId) => {
                  const original = nodeLookup.get(nodeId);
                  if (original) {
                    void selectNode(original);
                  }
                }}
              />
            )}
          </div>
        </div>
      </section>

      <aside className="border-app-border bg-app-surface w-full max-w-full border-t lg:w-[420px] lg:border-t-0">
        <div className="border-app-border border-b px-5 py-4">
          <div className="text-app-accent mb-2 text-xs font-semibold tracking-wide uppercase">
            {t("node.selected")}
          </div>
          <h3 className="text-app-ink text-xl font-semibold">
            {displayedNodeDetail.title}
          </h3>
          <p className="text-app-ink-muted mt-1 text-sm">
            {displayedNodeDetail.description}
          </p>
        </div>

        <div className="max-h-[calc(100vh-280px)] space-y-5 overflow-auto px-5 py-5">
          <div className="grid grid-cols-2 gap-3">
            <MetricCard
              label={t("status")}
              value={t(`statuses.${displayedNodeDetail.status}`)}
            />
            <MetricCard
              label={t("node.duration")}
              value={formatDuration(displayedNodeDetail.duration_ms)}
            />
            <MetricCard
              label={t("node.started")}
              value={displayedNodeDetail.started_at ?? "-"}
              mono
            />
            <MetricCard
              label={t("node.completed")}
              value={displayedNodeDetail.completed_at ?? "-"}
              mono
            />
          </div>

          <KeyValueSection
            title={t("node.inputs")}
            values={displayedNodeDetail.inputs}
          />
          <KeyValueSection
            title={t("node.outputs")}
            values={displayedNodeDetail.outputs}
          />
          <KeyValueSection
            title={t("node.config")}
            values={displayedNodeDetail.config}
          />
          <KeyValueSection
            title={t("node.metrics")}
            values={displayedNodeDetail.metrics}
          />

          <section>
            <h4 className="text-app-ink-subtle mb-2 text-xs font-semibold tracking-wide uppercase">
              {t("node.logs")}
            </h4>
            <div
              className="bg-app-subtle text-app-ink space-y-1 rounded-lg p-3 text-xs"
              style={{
                fontFamily:
                  "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace",
              }}
            >
              {loadingNode ? (
                <LoadingState
                  compact
                  title={t("node.loading")}
                  className="rounded px-0 py-0 text-xs"
                />
              ) : null}
              {displayedNodeDetail.logs.length === 0 && !loadingNode ? (
                <p>{t("node.noLogs")}</p>
              ) : null}
              {displayedNodeDetail.logs.map((line) => (
                <p key={line}>- {line}</p>
              ))}
            </div>
          </section>

          {displayedNodeDetail.error_message ? (
            <section className="border-app-danger bg-app-danger-soft rounded-lg border p-3">
              <h4 className="text-app-danger mb-1 text-xs font-semibold tracking-wide uppercase">
                {t("node.error")}
              </h4>
              <p className="text-app-danger text-sm">
                {displayedNodeDetail.error_message}
              </p>
            </section>
          ) : null}
        </div>
      </aside>
    </div>
  );
}

type MetricCardProps = {
  label: string;
  value: string;
  mono?: boolean;
};

function MetricCard({ label, value, mono = false }: MetricCardProps) {
  return (
    <div className="border-app-border bg-app-subtle rounded-lg border p-3">
      <p className="text-app-ink-subtle mb-1 text-[11px] font-semibold tracking-wide uppercase">
        {label}
      </p>
      <p
        className={`text-app-ink text-sm font-semibold ${mono ? "break-all" : ""}`}
        style={{
          fontFamily: mono
            ? "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace"
            : undefined,
        }}
      >
        {value}
      </p>
    </div>
  );
}

type KeyValueSectionProps = {
  title: string;
  values: Record<string, unknown>;
};

function KeyValueSection({ title, values }: KeyValueSectionProps) {
  const t = useTranslations("pipeline");
  const entries = Object.entries(values);
  return (
    <section>
      <h4 className="text-app-ink-subtle mb-2 text-xs font-semibold tracking-wide uppercase">
        {title}
      </h4>
      <div className="border-app-border bg-app-surface overflow-hidden rounded-lg border">
        {entries.length === 0 ? (
          <div className="p-2">
            <EmptyState compact title={t("node.noData")} />
          </div>
        ) : (
          entries.map(([key, value]) => (
            <div
              key={key}
              className="border-app-border grid grid-cols-2 gap-2 border-b px-3 py-2 last:border-b-0"
            >
              <span className="text-app-ink-subtle text-xs font-semibold tracking-wide uppercase">
                {key}
              </span>
              <span
                className="text-app-ink text-xs"
                style={{
                  fontFamily:
                    "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace",
                }}
              >
                {stringifyValue(value)}
              </span>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
