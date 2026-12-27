/** Typed client of the automation routes (technical design T10). */

import type { components } from "@/lib/api/generated/schema";
import { apiRequest, apiRequestVoid } from "@/lib/api/request";
import type { Served } from "@/lib/api/schema-helpers";

type Schemas = components["schemas"];

export type AutomationSchedule = Served<Schemas["Schedule"]>;
export type AutomationOptions = Served<Schemas["AutomationOptions"]>;
export type Automation = Served<Schemas["AutomationResponse"]>;
export type AutomationList = Served<Schemas["AutomationListResponse"]>;
export type AutomationSwitch = AutomationList["switch"];
export type AutomationDraft = Schemas["Draft"] & {
  schedule: AutomationSchedule;
};
export type AutomationDraftReply = Omit<
  Served<Schemas["DraftResponse"]>,
  "draft"
> & { draft: AutomationDraft | null };
export type AutomationGallery = Served<Schemas["GalleryResponse"]>;
export type AutomationGalleryItem = AutomationGallery["items"][number];
export type AutomationRun = Served<Schemas["RunResponse"]>;
export type AutomationResult = Served<Schemas["ResultResponse"]>;
export type AutomationResultPart = AutomationResult["parts"][number];
export type AutomationResultList = Served<Schemas["ResultListResponse"]>;
export type AutomationResultSummary = AutomationResultList["items"][number];
export type AutomationRating = Schemas["AutomationRating"];
export type AutomationPreviewRequest = Schemas["PreviewRequest"];
export type AutomationCreateRequest = Schemas["CreateAutomationRequest"];
export type AutomationUpdateRequest = Schemas["UpdateAutomationRequest"];
export type AdminAutomation = Served<Schemas["AdminAutomation"]>;
export type AdminAutomationList = Served<
  Schemas["AdminAutomationListResponse"]
>;
export type AdminAutomationSettings = Schemas["AdminAutomationSettings"];
export type AdminAutomationSettingsUpdate = Partial<
  Schemas["UpdateAdminAutomationSettings"]
>;

/** Where an automation looks, as it is stored: IDs only. */
export type AutomationScope = {
  mode: "all" | "collections" | "connections" | "documents";
  collection_ids?: string[];
  connection_ids?: string[];
  document_ids?: string[];
};

const base = "/automations";
const one = (id: string) => `${base}/${encodeURIComponent(id)}`;
const result = (id: string) => `${base}/results/${encodeURIComponent(id)}`;
const admin = "/admin/automations";

export const getAutomationGallery = () =>
  apiRequest<AutomationGallery>(`${base}/gallery`);

export const draftAutomation = (
  text: string,
  timezone: string,
  repeatQuestion = false,
) =>
  apiRequest<AutomationDraftReply>(`${base}/draft`, {
    method: "POST",
    json: { text, timezone, repeat_question: repeatQuestion },
  });

export const previewAutomation = (payload: AutomationPreviewRequest) =>
  apiRequest<AutomationRun>(`${base}/preview`, {
    method: "POST",
    json: payload,
  });

export const getAutomationRun = (runId: string) =>
  apiRequest<AutomationRun>(`${base}/runs/${encodeURIComponent(runId)}`);

/** Saves and turns on. The same key with the same card is answered once. */
export const createAutomation = (
  payload: AutomationCreateRequest,
  idempotencyKey: string,
) =>
  apiRequest<Automation>(base, {
    method: "POST",
    json: payload,
    headers: { "Idempotency-Key": idempotencyKey },
  });

export const listAutomations = () => apiRequest<AutomationList>(base);

export const updateAutomation = (
  id: string,
  payload: AutomationUpdateRequest,
) => apiRequest<Automation>(one(id), { method: "PATCH", json: payload });

export const deleteAutomation = (id: string) =>
  apiRequestVoid(one(id), { method: "DELETE" });

export const runAutomation = (id: string) =>
  apiRequest<AutomationRun>(`${one(id)}/run`, { method: "POST" });

export const pauseAutomation = (id: string) =>
  apiRequest<Automation>(`${one(id)}/pause`, { method: "POST" });

export const resumeAutomation = (id: string) =>
  apiRequest<Automation>(`${one(id)}/resume`, { method: "POST" });

export const listAutomationResults = (query: {
  unread?: boolean;
  automation_id?: string;
  cursor?: string;
  limit?: number;
}) => apiRequest<AutomationResultList>(`${base}/results`, { query });

export const getAutomationResult = (id: string) =>
  apiRequest<AutomationResult>(result(id));

export const markAutomationResultRead = (id: string) =>
  apiRequestVoid(`${result(id)}/read`, { method: "PUT" });

export const rateAutomationResult = (id: string, rating: AutomationRating) =>
  apiRequestVoid(`${result(id)}/rating`, { method: "PUT", json: { rating } });

/** A new chat that starts with the result. */
export const followUpAutomationResult = (id: string) =>
  apiRequest<Schemas["FollowUpResponse"]>(`${result(id)}/follow-up`, {
    method: "POST",
  });

export const listAdminAutomations = (query: {
  needs_attention?: boolean;
  cursor?: string;
}) => apiRequest<AdminAutomationList>(admin, { query });

export const getAdminAutomationSettings = () =>
  apiRequest<AdminAutomationSettings>(`${admin}/settings`);

export const updateAdminAutomationSettings = (
  payload: AdminAutomationSettingsUpdate,
) =>
  apiRequest<AdminAutomationSettings>(`${admin}/settings`, {
    method: "PUT",
    json: payload,
  });

export const pauseAdminAutomation = (id: string) =>
  apiRequestVoid(`${admin}/${encodeURIComponent(id)}/pause`, {
    method: "POST",
  });

export const takeOverAutomation = (id: string) =>
  apiRequest<Automation>(`${admin}/${encodeURIComponent(id)}/take-over`, {
    method: "POST",
  });
