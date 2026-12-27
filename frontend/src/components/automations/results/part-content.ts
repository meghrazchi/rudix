import type { AutomationResult } from "@/lib/api/automations";

type Part = AutomationResult["parts"][number];

export type PartCitation = {
  index: number;
  document_id: string;
  chunk_id: string | null;
  filename: string;
  page: number | null;
  snippet: string;
};

export type TextContent = {
  role: "answer" | "summary" | "notice";
  text?: string;
  citations?: PartCitation[];
  /** A fixed sentence of the page (`role: "notice"`). */
  code?: string;
};

export type DocumentRow = {
  group: string;
  document_id: string;
  title: string;
  at: string;
  /** Name of the connected source; null for an uploaded document. */
  source?: string | null;
  quote?: string;
  page?: number | null;
  chunk_id?: string | null;
};

export type DateRow = {
  group: "dates";
  document_id: string;
  title: string;
  kind: string;
  /** Name of a date field of the organization. */
  label: string | null;
  date: string;
  days_left: number;
  owner: string | null;
  is_new: boolean;
};

export type ProblemRow = {
  group: "source_problems";
  connection_id: string;
  name: string;
  problem: string;
  since: string;
  is_new: boolean;
};

export type Figure = { name: string; value: number };

export type ResultContent = {
  texts: TextContent[];
  /** Rows under their heading, in the order the server sent them. */
  groups: [string, (DocumentRow | DateRow | ProblemRow)[]][];
  figures: Figure[];
  hidden: boolean;
};

/** Parts by kind. Part types of a newer server are left out. */
export function sortParts(parts: readonly Part[]): ResultContent {
  const groups = new Map<string, (DocumentRow | DateRow | ProblemRow)[]>();
  const texts: TextContent[] = [];
  const figures: Figure[] = [];
  for (const { type, content } of parts) {
    if (type === "text") texts.push(content as TextContent);
    if (type === "figures") figures.push(content as Figure);
    if (type === "list" || type === "table") {
      const row = content as DocumentRow | DateRow | ProblemRow;
      groups.set(row.group, [...(groups.get(row.group) ?? []), row]);
    }
  }
  return {
    texts,
    groups: [...groups],
    figures: figures.filter((figure) => figure.value > 0),
    hidden: parts.some((part) => part.type === "hidden"),
  };
}

export const documentHref = (documentId: string, chunkId?: string | null) =>
  `/documents/${encodeURIComponent(documentId)}${
    chunkId ? `?chunk_id=${encodeURIComponent(chunkId)}` : ""
  }`;
