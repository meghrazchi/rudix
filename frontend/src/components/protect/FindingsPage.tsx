"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { When } from "@/components/admin/kit/When";
import { MutationError } from "@/components/protect/parts";
import { ProtectPage } from "@/components/protect/ProtectShell";
import {
  Badge,
  Button,
  DataTable,
  useUrlFilter,
  useUrlState,
  type TableColumn,
} from "@/components/ui";
import {
  listContentDetectors,
  listFindings,
  reviewFinding,
} from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import {
  FINDING_STATUSES,
  type ContentFinding,
  type ContentFindingPage,
} from "@/lib/schemas/content-protection";
import { useEffectivePermissions } from "@/lib/use-permissions";

const PAGE_SIZE = 50;
const SHOWN_PLACES = 5;
const CONFIDENCES = ["high", "medium"] as const;

function ReviewButton({ finding }: { finding: ContentFinding }) {
  const t = useTranslations("protect.findings");
  const queryClient = useQueryClient();
  const review = useMutation({
    mutationFn: (status: "open" | "accepted") =>
      reviewFinding(finding.id, status),
    onSuccess: () =>
      Promise.all(
        [protectKeys.findingLists, protectKeys.scanInsights].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      ),
  });
  const isOpen = finding.status === "open";
  return (
    <>
      <Button
        size="sm"
        loading={review.isPending}
        onClick={() => review.mutate(isOpen ? "accepted" : "open")}
      >
        {t(isOpen ? "accept" : "reopen")}
      </Button>
      <MutationError error={review.error} />
    </>
  );
}

/** What was found and where: never the text itself. */
function Places({ finding }: { finding: ContentFinding }) {
  const t = useTranslations("protect.findings");
  const places = finding.locations
    .slice(0, SHOWN_PLACES)
    .map((place) =>
      place.page === null
        ? t("chunk", { number: (place.chunk_index ?? 0) + 1 })
        : t("page", { number: place.page }),
    );
  const more = finding.locations.length - places.length;
  return (
    <>
      <span className="text-app-ink block">
        {finding.detector_name}: {t("matches", { count: finding.match_count })}
      </span>
      {places.length > 0 ? (
        <span className="text-app-ink-subtle block text-[13px]">
          {places.join(", ")}
          {more > 0 ? ` ${t("morePlaces", { count: more })}` : ""}
        </span>
      ) : null}
    </>
  );
}

/** Where sensitive content is: counts and places, never the matched text. */
export function FindingsPage() {
  const t = useTranslations("protect");
  const { hasPermission } = useEffectivePermissions();
  // The list starts with what is open; "all" stands for no filter.
  const [status, setStatus] = useUrlState("status", "open", [
    ...FINDING_STATUSES,
    "all",
  ]);
  const [detector, setDetector] = useUrlFilter("detector");
  const [confidence, setConfidence] = useUrlFilter("confidence", CONFIDENCES);
  const [shared, setShared] = useUrlFilter("shared", ["widely"]);
  const detectors = useQuery({
    queryKey: protectKeys.detectors,
    queryFn: listContentDetectors,
  });
  const filters = {
    status: status === "all" ? undefined : status,
    detector_id: detector ?? undefined,
    confidence: confidence ?? undefined,
    over_shared: shared ? true : undefined,
  };
  const list = useInfiniteList<ContentFindingPage, ContentFinding>({
    queryKey: protectKeys.findings(filters),
    pageSize: PAGE_SIZE,
    fetchPage: ({ cursor }) =>
      listFindings(filters, { cursor, limit: PAGE_SIZE }),
  });

  const columns: TableColumn<ContentFinding>[] = [
    {
      id: "document",
      header: t("findings.document"),
      cell: (finding) =>
        finding.document_name ? (
          <Link
            href={`/documents/${finding.document_id}`}
            dir="auto"
            className="app-focus rounded font-medium break-words hover:underline"
          >
            {finding.document_name}
          </Link>
        ) : (
          t("findings.hiddenDocument")
        ),
    },
    {
      id: "found",
      header: t("findings.found"),
      cell: (finding) => <Places finding={finding} />,
    },
    {
      id: "status",
      header: t("issues.status"),
      cell: (finding) => (
        <span className="flex flex-wrap items-center gap-2">
          {t(`findingStatus.${finding.status}`)}
          {finding.over_shared ? (
            <Badge tone="danger">{t("findings.overShared")}</Badge>
          ) : null}
          {finding.document_restricted_from_ai ? (
            <Badge tone="warning">{t("findings.restricted")}</Badge>
          ) : null}
        </span>
      ),
    },
    {
      id: "confidence",
      hideOnPhone: true,
      header: t("findings.confidence"),
      cell: (finding) => t(`confidence.${finding.confidence}`),
    },
    {
      id: "lastSeen",
      hideOnPhone: true,
      header: t("issues.lastSeen"),
      cell: (finding) => <When value={finding.last_seen_at} />,
    },
    ...(hasPermission("ai_security:manage")
      ? [
          {
            id: "review",
            header: t("findings.review"),
            cell: (finding: ContentFinding) =>
              finding.status === "remediated" ? (
                "-"
              ) : (
                <ReviewButton finding={finding} />
              ),
          },
        ]
      : []),
  ];

  return (
    <ProtectPage page="findings" description={t("findings.description")}>
      <DataTable
        label={t("nav.findings")}
        columns={columns}
        storageKey="protect-findings"
        rows={list.items}
        rowId={(finding) => finding.id}
        filters={[
          {
            id: "status",
            label: t("issues.status"),
            value: status === "all" ? null : status,
            initial: "open",
            onChange: (value) => setStatus((value ?? "all") as typeof status),
            options: FINDING_STATUSES.map((value) => ({
              value,
              label: t(`findingStatus.${value}`),
            })),
          },
          {
            id: "detector",
            label: t("findings.detector"),
            value: detector,
            onChange: setDetector,
            options: (detectors.data ?? []).map((item) => ({
              value: item.id,
              label: item.name,
            })),
          },
          {
            id: "confidence",
            label: t("findings.confidence"),
            value: confidence,
            onChange: (value) => setConfidence(value as typeof confidence),
            options: CONFIDENCES.map((value) => ({
              value,
              label: t(`confidence.${value}`),
            })),
          },
          {
            id: "shared",
            label: t("findings.sharing"),
            value: shared,
            onChange: (value) => setShared(value as typeof shared),
            options: [{ value: "widely", label: t("findings.overShared") }],
          },
        ]}
        paging={{
          kind: "more",
          shown: list.items.length,
          hasMore: list.hasMore,
          isLoadingMore: list.isLoadingMore,
          onLoadMore: list.loadMore,
        }}
        isLoading={list.query.isPending}
        error={list.query.data ? null : list.query.error}
        onRetry={() => void list.query.refetch()}
        emptyTitle={t("findings.emptyTitle")}
        emptyDescription={t("findings.emptyDescription")}
      />
    </ProtectPage>
  );
}
