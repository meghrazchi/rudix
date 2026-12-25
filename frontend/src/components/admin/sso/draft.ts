import type { SSOConfig, UpsertSSOConfigRequest } from "@/lib/api/sso";

/** The form as text fields. */
export type SsoDraft = {
  domain: string;
  sso_type: "saml" | "oidc";
  enabled: boolean;
  idp_metadata_url: string;
  idp_metadata_xml: string;
  idp_sso_url: string;
  idp_entity_id: string;
  idp_certificate: string;
  change_note: string;
  input_mode: "url" | "xml";
};

export function toDraft(config: SSOConfig | null): SsoDraft {
  return {
    domain: config?.domain ?? "",
    sso_type: config?.sso_type ?? "saml",
    enabled: config?.enabled ?? false,
    idp_metadata_url: config?.idp_metadata_url ?? "",
    idp_metadata_xml: "",
    idp_sso_url: config?.idp_sso_url ?? "",
    idp_entity_id: config?.idp_entity_id ?? "",
    // The stored certificate is never sent back; empty keeps it on save.
    idp_certificate: "",
    change_note: "",
    input_mode: config && !config.idp_metadata_url ? "xml" : "url",
  };
}

export const trimOrNull = (value: string): string | null =>
  value.trim() || null;

export function toRequest(draft: SsoDraft): UpsertSSOConfigRequest {
  const usesUrl = draft.input_mode === "url";
  return {
    domain: draft.domain.trim(),
    sso_type: draft.sso_type,
    enabled: draft.enabled,
    idp_metadata_url: usesUrl ? trimOrNull(draft.idp_metadata_url) : null,
    idp_metadata_xml: usesUrl ? null : trimOrNull(draft.idp_metadata_xml),
    idp_sso_url: trimOrNull(draft.idp_sso_url),
    idp_entity_id: trimOrNull(draft.idp_entity_id),
    idp_certificate: trimOrNull(draft.idp_certificate),
    change_note: trimOrNull(draft.change_note),
  };
}
