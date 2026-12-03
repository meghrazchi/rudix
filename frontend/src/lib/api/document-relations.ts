import type { components } from "@/lib/api/generated/schema";
import { apiRequest } from "@/lib/api/request";
import type { Served } from "@/lib/api/schema-helpers";

type Schemas = components["schemas"];

/** Document relation API (R14-08), used by the "Related documents" tab (R14-09). */
export type DocumentRelationType = Schemas["DocumentRelationType"];
export type RelatedDocumentItem = Served<Schemas["RelatedDocumentItem"]>;
export type RelatedDocumentsResponse = Served<
  Schemas["RelatedDocumentsResponse"]
>;
export type RelationGraphNode = Served<Schemas["GraphNode"]>;
export type RelationGraphEdge = Served<Schemas["GraphEdge"]>;
export type RelationGraphResponse = Served<Schemas["RelationGraphResponse"]>;

export type DocumentRelationsParams = {
  limit?: number;
  offset?: number;
  types?: DocumentRelationType[];
};

export type DocumentRelationGraphParams = {
  depth?: 1 | 2;
  limit?: number;
};

/** Related documents grouped by relation type, with reason and evidence. */
export async function getDocumentRelations(
  documentId: string,
  params: DocumentRelationsParams = {},
): Promise<RelatedDocumentsResponse> {
  return apiRequest<RelatedDocumentsResponse>(
    `/documents/${encodeURIComponent(documentId)}/relations`,
    {
      query: {
        limit: params.limit,
        offset: params.offset,
        types: params.types,
      },
    },
  );
}

/** Nodes and edges within one or two hops of the document (server-capped). */
export async function getDocumentRelationGraph(
  documentId: string,
  params: DocumentRelationGraphParams = {},
): Promise<RelationGraphResponse> {
  return apiRequest<RelationGraphResponse>(
    `/documents/${encodeURIComponent(documentId)}/relations/graph`,
    { query: { depth: params.depth, limit: params.limit } },
  );
}
