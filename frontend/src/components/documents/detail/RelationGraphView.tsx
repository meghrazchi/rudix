"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import type { RelationGraphResponse } from "@/lib/api/document-relations";

const WIDTH = 360;
const HEIGHT = 260;
const CENTER_X = WIDTH / 2;
const CENTER_Y = HEIGHT / 2;
const RING_RADIUS: Record<number, number> = { 1: 80, 2: 115 };
const LABEL_MAX = 18;

type Translate = ReturnType<typeof useTranslations>;

/** The translated reason code; unknown codes read as a generic relation. */
export function relationReasonLabel(t: Translate, reason: string): string {
  const key = `reasons.${reason}`;
  return t.has(key) ? t(key) : t("reasons.related");
}

type Point = { x: number; y: number };

function shortLabel(value: string): string {
  return value.length > LABEL_MAX ? `${value.slice(0, LABEL_MAX - 1)}…` : value;
}

/** Seeds at the centre, other documents on one ring per hop, evenly spaced. */
export function layoutNodes(graph: RelationGraphResponse): Map<string, Point> {
  const positions = new Map<string, Point>();
  const seeds = graph.nodes.filter((node) => node.is_seed);
  seeds.forEach((node, index) => {
    positions.set(node.document.document_id, {
      x: CENTER_X + index * 24,
      y: CENTER_Y,
    });
  });
  for (const hops of [1, 2]) {
    const ring = graph.nodes.filter(
      (node) => !node.is_seed && Math.min(node.hops, 2) === hops,
    );
    ring.forEach((node, index) => {
      const angle = (2 * Math.PI * index) / ring.length - Math.PI / 2;
      const radius = RING_RADIUS[hops];
      positions.set(node.document.document_id, {
        x: Math.round(CENTER_X + radius * Math.cos(angle)),
        y: Math.round(CENTER_Y + radius * Math.sin(angle)),
      });
    });
  }
  return positions;
}

/**
 * A small relation graph (R14-09): the document in the centre and related documents
 * around it, with a text list of the same relations for screen readers and links.
 */
export function RelationGraphView({ graph }: { graph: RelationGraphResponse }) {
  const t = useTranslations("documents.relations");
  const positions = layoutNodes(graph);
  const names = new Map(
    graph.nodes.map((node) => [
      node.document.document_id,
      node.document.filename,
    ]),
  );

  return (
    <div className="space-y-3" data-testid="relation-graph">
      <svg
        role="img"
        aria-label={t("graph.aria", { count: graph.edges.length })}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="border-app-border bg-app-surface h-auto w-full max-w-xl rounded-lg border"
      >
        {graph.edges.map((edge) => {
          const from = positions.get(edge.from_document_id);
          const to = positions.get(edge.to_document_id);
          if (!from || !to) return null;
          return (
            <line
              key={edge.relation_id}
              x1={from.x}
              y1={from.y}
              x2={to.x}
              y2={to.y}
              stroke="var(--app-border-control)"
              strokeWidth={1.5}
            />
          );
        })}
        {graph.nodes.map((node) => {
          const point = positions.get(node.document.document_id);
          if (!point) return null;
          return (
            <g key={node.document.document_id}>
              <circle
                cx={point.x}
                cy={point.y}
                r={node.is_seed ? 9 : 6}
                fill={node.is_seed ? "var(--app-accent)" : "var(--app-surface)"}
                stroke="var(--app-accent)"
                strokeWidth={1.5}
              />
              <text
                x={point.x}
                y={point.y + (node.is_seed ? 22 : 18)}
                textAnchor="middle"
                className="fill-app-accent text-xs"
              >
                {shortLabel(node.document.filename)}
              </text>
            </g>
          );
        })}
      </svg>
      <ul className="text-app-ink space-y-1 text-xs">
        {graph.edges.map((edge) => (
          <li key={edge.relation_id}>
            <Link
              href={`/documents/${encodeURIComponent(edge.from_document_id)}`}
              className="text-app-accent font-semibold hover:underline"
            >
              {names.get(edge.from_document_id) ?? t("unknownDocument")}
            </Link>{" "}
            <span>{relationReasonLabel(t, edge.reason)}</span>{" "}
            <Link
              href={`/documents/${encodeURIComponent(edge.to_document_id)}`}
              className="text-app-accent font-semibold hover:underline"
            >
              {names.get(edge.to_document_id) ?? t("unknownDocument")}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
