import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
} from "vitest";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";

import {
  failureReason,
  listModelCredentials,
  reauthenticate,
  revokeModelCredential,
  setModelCredential,
  updateModelCredentialPolicy,
  verifyModelCredential,
} from "@/lib/api/model-credentials";
import { ApiClientError } from "@/lib/api/errors";

const base = "http://api.test";
const SUMMARY = {
  provider: "openai",
  label: "Production",
  last4: "7890",
  status: "active",
  base_url: null,
  last_verified_at: null,
  last_used_at: null,
  last_error_code: null,
  version: 1,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

let captured: {
  path: string;
  method: string;
  headers: Headers;
  body: unknown;
}[] = [];

async function record(request: Request) {
  const text = await request.text();
  captured.push({
    path: new URL(request.url).pathname,
    method: request.method,
    headers: request.headers,
    body: text ? JSON.parse(text) : null,
  });
}

const server = setupServer(
  http.get(`${base}/model-credentials`, () =>
    HttpResponse.json({
      items: [SUMMARY],
      own_keys_only: false,
      platform_key_fallback_enabled: true,
    }),
  ),
  http.put(`${base}/model-credentials/:provider`, async ({ request }) => {
    await record(request);
    return HttpResponse.json({ outcome: "set", credential: SUMMARY });
  }),
  http.post(
    `${base}/model-credentials/:provider/verify`,
    async ({ request }) => {
      await record(request);
      return HttpResponse.json({
        verified: false,
        reason: "invalid_key",
        credential: SUMMARY,
      });
    },
  ),
  http.delete(`${base}/model-credentials/:provider`, async ({ request }) => {
    await record(request);
    return new HttpResponse(null, { status: 204 });
  }),
  http.patch(`${base}/model-credentials/policy`, async ({ request }) => {
    await record(request);
    return HttpResponse.json({
      own_keys_only: true,
      platform_key_fallback_enabled: true,
    });
  }),
  http.post(`${base}/auth/reauthenticate`, async ({ request }) => {
    await record(request);
    return HttpResponse.json({ reauth_token: "tok", expires_in: 300 });
  }),
);

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());
beforeEach(() => {
  process.env.NEXT_PUBLIC_API_URL = base;
  captured = [];
});

describe("model credentials client", () => {
  it("lists keys (no secret field in the parsed shape)", async () => {
    const result = await listModelCredentials();
    expect(result.items[0].last4).toBe("7890");
    expect(JSON.stringify(result)).not.toMatch(/api_key|secret/);
  });

  it("rejects a response that does not match the contract", async () => {
    server.use(
      http.get(`${base}/model-credentials`, () =>
        HttpResponse.json({ items: 1 }),
      ),
    );
    await expect(listModelCredentials()).rejects.toThrow();
  });

  it("sets a key with the re-auth header and a null base URL when blank", async () => {
    const result = await setModelCredential(
      {
        provider: "anthropic",
        apiKey: "sk-ant-12345678",
        label: "L",
        baseUrl: "",
      },
      "reauth-token",
    );
    expect(result.outcome).toBe("set");
    expect(captured[0]).toMatchObject({
      path: "/model-credentials/anthropic",
      method: "PUT",
      body: { api_key: "sk-ant-12345678", label: "L", base_url: null },
    });
    expect(captured[0].headers.get("X-Rudix-Reauth")).toBe("reauth-token");
  });

  it("omits the re-auth header when there is no token", async () => {
    await setModelCredential({
      provider: "openai",
      apiKey: "sk-12345678",
      label: "L",
    });
    expect(captured[0].headers.get("X-Rudix-Reauth")).toBeNull();
    await revokeModelCredential("openai");
    expect(captured[1].headers.get("X-Rudix-Reauth")).toBeNull();
  });

  it("verifies, revokes with the header, and updates the policy", async () => {
    const verified = await verifyModelCredential("gemini");
    expect(verified.reason).toBe("invalid_key");
    await revokeModelCredential("gemini", "tok2");
    expect(captured[1]).toMatchObject({
      path: "/model-credentials/gemini",
      method: "DELETE",
    });
    expect(captured[1].headers.get("X-Rudix-Reauth")).toBe("tok2");
    const policy = await updateModelCredentialPolicy(true);
    expect(policy.own_keys_only).toBe(true);
    expect(captured[2].body).toEqual({ own_keys_only: true });
  });

  it("keeps a wrong password from being treated as session expiry", async () => {
    let refreshCalls = 0;
    server.use(
      http.post(`${base}/auth/reauthenticate`, () =>
        HttpResponse.json(
          { detail: { code: "invalid_password", message: "Wrong password" } },
          { status: 401 },
        ),
      ),
      http.post(`${base}/auth/refresh`, () => {
        refreshCalls += 1;
        return HttpResponse.json({}, { status: 200 });
      }),
    );
    const error = await reauthenticate("bad").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiClientError);
    expect((error as ApiClientError).status).toBe(401);
    expect(JSON.stringify(error)).toContain("invalid_password");
    expect(refreshCalls).toBe(0);
  });

  it("reauthenticates with the password and returns the token", async () => {
    const result = await reauthenticate("pw");
    expect(result.reauth_token).toBe("tok");
    expect(captured[0].body).toEqual({ password: "pw" });
  });

  it("surfaces API errors as ApiClientError with the safe reason", async () => {
    server.use(
      http.put(`${base}/model-credentials/openai`, () =>
        HttpResponse.json(
          {
            detail: {
              code: "verification_failed",
              message: "m",
              reason: "invalid_key",
            },
          },
          { status: 422 },
        ),
      ),
    );
    const error = await setModelCredential({
      provider: "openai",
      apiKey: "sk-12345678",
      label: "L",
    }).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiClientError);
    expect(failureReason(error)).toBe("invalid_key");
  });
});

describe("failureReason", () => {
  it("reads only a string reason from error details", () => {
    expect(failureReason({ details: { reason: "network" } })).toBe("network");
    expect(failureReason({ details: { reason: 3 } })).toBeNull();
    expect(failureReason({ details: "text" })).toBeNull();
    expect(failureReason({ details: null })).toBeNull();
    expect(failureReason(null)).toBeNull();
  });
});
