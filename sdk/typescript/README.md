# @rudix/api-types

TypeScript types for the Rudix public API. They are generated from
`docs/api/openapi.public.json` with `openapi-typescript`; nothing here is written by hand and
there is no runtime code. The guide is `docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md`.

The package version follows the backend version. It is marked `private` and the repository
has no publish job: publishing to a registry is an operator step (remove `private`, then
publish from this folder).

## Typed fetch example

```ts
import type { components, paths } from "@rudix/api-types";

type ChatRequest = components["schemas"]["ChatQueryRequest"];
type ChatResponse =
  paths["/api/v1/chat"]["post"]["responses"]["200"]["content"]["application/json"];

const baseUrl = "https://rudix.example.com";
const apiKey = process.env.RUDIX_API_KEY ?? ""; // rudix_... with the chat:write scope

export async function ask(question: string): Promise<ChatResponse> {
  const body: ChatRequest = { question, rerank: true };
  const response = await fetch(`${baseUrl}/api/v1/chat`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error =
      (await response.json()) as components["schemas"]["ErrorEnvelope"];
    throw new Error(`${error.error.code}: ${error.error.message}`);
  }
  return (await response.json()) as ChatResponse;
}
```

`openapi-typescript` types request fields that have a server default (such as `rerank`) as
required; pass them explicitly or build the body with `Partial<...>` where that suits you.

## Regenerate

```bash
cd backend && .venv/bin/python scripts/export_openapi.py --public ../docs/api/openapi.public.json
cd ../frontend && node scripts/generate-sdk-types.mjs        # --check in CI
```
