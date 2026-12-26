"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { CopyField } from "@/components/admin/kit/CopyField";
import { Disclosure, Facts } from "@/components/admin/kit/Section";
import type { MCPStatusResponse } from "@/lib/api/mcp";

/** How to connect an outside app, and what the server reports. */
export function McpConnect({ status }: { status: MCPStatusResponse }) {
  const t = useTranslations("adminMcp.connect");
  const url = `http://<host>:${status.http_port}${status.http_path}`;
  const example = {
    mcpServers: {
      rudix: { url, headers: { Authorization: "Bearer <your-api-key>" } },
    },
  };
  const broken = status.failed_dependencies;
  return (
    <div className="max-w-[880px] space-y-5">
      <p className="text-app-ink-muted text-sm">
        {t("text")}{" "}
        <Link
          href="/admin/developers/api-keys"
          className="app-focus text-app-accent rounded underline"
        >
          {t("keys")}
        </Link>
      </p>
      <CopyField label={t("address")} value={url} />
      <CopyField label={t("example")} value={JSON.stringify(example)} />
      <Disclosure label={t("server")}>
        <Facts
          columns={3}
          items={[
            {
              label: t("state"),
              value: broken.length
                ? t("broken", { names: broken.join(", ") })
                : t("works"),
            },
            { label: t("name"), value: status.server_name },
            { label: t("transport"), value: status.transport },
            {
              label: t("signIn"),
              value: t(status.auth_required ? "keyNeeded" : "open"),
            },
            {
              label: t("rate"),
              value: status.rate_limit_enabled
                ? t("ratePer", {
                    requests: status.rate_limit_requests,
                    seconds: status.rate_limit_window_seconds,
                  })
                : t("noRate"),
            },
          ]}
        />
        <p className="text-app-ink-muted mt-4 text-sm">
          {t("process")}{" "}
          <code dir="ltr" className="text-[13px]">
            python -m app.mcp.main
          </code>
        </p>
      </Disclosure>
    </div>
  );
}
