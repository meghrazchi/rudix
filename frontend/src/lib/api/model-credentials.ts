import { apiRequest } from "@/lib/api/request";
import {
  modelCredentialListSchema,
  modelCredentialPolicySchema,
  modelCredentialSetResultSchema,
  modelCredentialVerifyResultSchema,
  reauthResponseSchema,
  type ModelCredentialList,
  type ModelCredentialPolicy,
  type ModelCredentialProvider,
  type ModelCredentialSetResult,
  type ModelCredentialVerifyResult,
  type ReauthResponse,
} from "@/lib/schemas/model-credentials";

// Owner-only organization model keys (1.1.0, R11-09 API, R11-11 UI). Requests
// that carry a key are never retried and never logged; responses have no
// secret field at all (only `last4`).

export const MODEL_CREDENTIALS_PATH = "/model-credentials";
export const REAUTHENTICATE_PATH = "/auth/reauthenticate";
export const REAUTH_HEADER = "X-Rudix-Reauth";

function reauthHeaders(token: string | null | undefined): HeadersInit {
  return token ? { [REAUTH_HEADER]: token } : {};
}

export async function listModelCredentials(): Promise<ModelCredentialList> {
  const data = await apiRequest<unknown>(MODEL_CREDENTIALS_PATH);
  return modelCredentialListSchema.parse(data);
}

export type SetModelCredentialInput = {
  provider: ModelCredentialProvider;
  apiKey: string;
  label: string;
  baseUrl?: string | null;
};

export async function setModelCredential(
  input: SetModelCredentialInput,
  reauthToken?: string | null,
): Promise<ModelCredentialSetResult> {
  const data = await apiRequest<unknown>(
    `${MODEL_CREDENTIALS_PATH}/${input.provider}`,
    {
      method: "PUT",
      headers: reauthHeaders(reauthToken),
      json: {
        api_key: input.apiKey,
        label: input.label,
        base_url: input.baseUrl || null,
      },
      retry: false,
    },
  );
  return modelCredentialSetResultSchema.parse(data);
}

export async function verifyModelCredential(
  provider: ModelCredentialProvider,
): Promise<ModelCredentialVerifyResult> {
  const data = await apiRequest<unknown>(
    `${MODEL_CREDENTIALS_PATH}/${provider}/verify`,
    { method: "POST", retry: false },
  );
  return modelCredentialVerifyResultSchema.parse(data);
}

export async function revokeModelCredential(
  provider: ModelCredentialProvider,
  reauthToken?: string | null,
): Promise<void> {
  await apiRequest<void>(`${MODEL_CREDENTIALS_PATH}/${provider}`, {
    method: "DELETE",
    headers: reauthHeaders(reauthToken),
    retry: false,
  });
}

export async function updateModelCredentialPolicy(
  ownKeysOnly: boolean,
): Promise<ModelCredentialPolicy> {
  const data = await apiRequest<unknown>(`${MODEL_CREDENTIALS_PATH}/policy`, {
    method: "PATCH",
    json: { own_keys_only: ownKeysOnly },
    retry: false,
  });
  return modelCredentialPolicySchema.parse(data);
}

/** Password check; returns a single-use token for X-Rudix-Reauth. */
export async function reauthenticate(
  password: string,
): Promise<ReauthResponse> {
  const data = await apiRequest<unknown>(REAUTHENTICATE_PATH, {
    method: "POST",
    json: { password },
    retry: false,
    // A wrong password is a 401 that must not look like session expiry.
    skipAuthRefresh: true,
  });
  return reauthResponseSchema.parse(data);
}

/** The safe reason code of a failed verification or set, if any. */
export function failureReason(error: unknown): string | null {
  const details = (error as { details?: unknown } | null)?.details;
  if (typeof details === "object" && details !== null) {
    const reason = (details as { reason?: unknown }).reason;
    if (typeof reason === "string") return reason;
  }
  return null;
}
