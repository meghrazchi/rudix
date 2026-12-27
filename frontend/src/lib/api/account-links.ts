import type { components } from "@/lib/api/generated/schema";
import { apiRequest } from "@/lib/api/request";

type Schemas = components["schemas"];

export type LinkableSource = Schemas["LinkableSourceResponse"];

export type LinkableSourceList = Schemas["LinkableSourceListResponse"];

export type SourceAccessReport = Schemas["SourceAccessReportResponse"];

/** What the provider sent back after the sign-in. No code: not finished. */
export type LinkResult = Required<Schemas["AccountLinkCompleteRequest"]>;

const base = (connectionId: string) =>
  `/connectors/${encodeURIComponent(connectionId)}`;

export async function listAccountLinks(): Promise<LinkableSourceList> {
  return apiRequest<LinkableSourceList>("/connectors/account-links");
}

/** The address of the provider where the person signs in. */
export async function startAccountLink(
  connectionId: string,
): Promise<Schemas["AccountLinkStartResponse"]> {
  return apiRequest(`${base(connectionId)}/account-link`, { method: "POST" });
}

export async function completeAccountLink(
  result: LinkResult,
): Promise<Schemas["AccountLinkCompleteResponse"]> {
  return apiRequest("/connectors/account-links/complete", {
    method: "POST",
    json: result,
  });
}

export async function removeAccountLink(connectionId: string): Promise<void> {
  return apiRequest<void>(`${base(connectionId)}/account-link`, {
    method: "DELETE",
  });
}

/** Counts of the source access of a connection; for owners and admins. */
export async function getSourceAccessCounts(
  connectionId: string,
): Promise<SourceAccessReport> {
  return apiRequest(`${base(connectionId)}/source-access`, {
    query: { limit: 1 },
  });
}
