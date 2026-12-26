"use client";

import { useId, useState, type ReactNode } from "react";
import { ChevronDown, Copy } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import type { OAuthScope } from "@/components/connectors/setup/oauthScopes";
import { IconButton } from "@/components/ui/IconButton";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";

type GuideKey =
  | "confluenceGuide"
  | "googleDriveGuide"
  | "microsoftGuide"
  | "notionGuide";

const CALLBACK_PATH = "/connectors/oauth/callback";
const BOX_CLASS = "border-app-border mt-2 rounded-lg border px-3 py-2";

function callbackUrl(): string {
  try {
    const apiUrl = getFrontendRuntimeConfig().apiUrl.replace(/\/$/, "");
    return `${apiUrl}${CALLBACK_PATH}`;
  } catch {
    // The runtime config is not available while rendering on the server.
    return `{API_BASE_URL}${CALLBACK_PATH}`;
  }
}

/** One-time preparation at the provider; closed until someone needs it. */
export function SetupGuide({
  guide,
  children,
}: {
  guide: GuideKey;
  /** GuideStep elements. */
  children: ReactNode;
}) {
  const t = useTranslations(`connectors.setup.${guide}`);
  const [isOpen, setIsOpen] = useState(false);
  const panelId = useId();
  return (
    <section className="border-app-border border-y text-sm">
      <button
        type="button"
        aria-expanded={isOpen}
        aria-controls={isOpen ? panelId : undefined}
        onClick={() => setIsOpen((open) => !open)}
        className="app-focus flex w-full items-start justify-between gap-3 rounded py-3 text-start"
      >
        <span>
          <span className="text-app-ink block font-medium">{t("title")}</span>
          <span className="text-app-ink-muted block">{t("subtitle")}</span>
        </span>
        <ChevronDown
          aria-hidden="true"
          className={clsx(
            "text-app-ink-subtle mt-0.5 h-4 w-4 shrink-0 transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </button>
      {isOpen ? (
        <div id={panelId} className="text-app-ink space-y-4 pb-5">
          <p>{t("introduction")}</p>
          <ol className="marker:text-app-ink-subtle list-decimal space-y-4 ps-5">
            {children}
          </ol>
          <p className="text-app-ink-muted">{t("readOnlyNote")}</p>
        </div>
      ) : null}
    </section>
  );
}

/** A numbered step: its name, what to do, and something to copy or check. */
export function GuideStep({
  title,
  link,
  instruction,
  children,
}: {
  title: string;
  /** Where the step happens: "open <link>, <instruction>". */
  link?: { open: string; href: string; label: string };
  instruction: string;
  children?: ReactNode;
}) {
  return (
    <li className="ps-1">
      <span className="font-medium">{title}</span>:{" "}
      {link ? (
        <>
          {link.open}{" "}
          <a
            href={link.href}
            target="_blank"
            rel="noopener noreferrer"
            className="app-focus text-app-accent rounded underline underline-offset-2"
          >
            {link.label}
          </a>
          ,{" "}
        </>
      ) : null}
      {instruction}
      {children}
    </li>
  );
}

/** The address the provider sends people back to, with a copy button. */
export function CallbackUrl({ copyLabel }: { copyLabel: string }) {
  const url = callbackUrl();
  return (
    <div className={clsx(BOX_CLASS, "flex items-center gap-2 py-1!")}>
      <bdi className="min-w-0 flex-1 font-mono text-xs break-all">{url}</bdi>
      <IconButton
        size="sm"
        label={copyLabel}
        icon={<Copy aria-hidden="true" className="h-4 w-4" />}
        onClick={() => void navigator.clipboard.writeText(url)}
      />
    </div>
  );
}

/** The access rights to add, with what each is for. */
export function ScopeList({
  guide,
  scopes,
}: {
  guide: Exclude<GuideKey, "notionGuide">;
  scopes: OAuthScope[];
}) {
  const t = useTranslations(`connectors.setup.${guide}`);
  return (
    <ul className={clsx(BOX_CLASS, "divide-app-border divide-y py-0!")}>
      {scopes.map(({ scope, required }, index) => (
        <li key={scope} className="py-2">
          <bdi className="block font-mono text-xs break-all">{scope}</bdi>
          <span className="text-app-ink-muted">
            {t(`scopeDescription${index + 1}`)} (
            {t(required ? "required" : "recommended")})
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Lines to copy as they are; always left to right. */
export function CodeLines({ lines }: { lines: string[] }) {
  return (
    <pre
      dir="ltr"
      className={clsx(
        BOX_CLASS,
        "overflow-x-auto text-start font-mono text-xs leading-5",
      )}
    >
      {lines.join("\n")}
    </pre>
  );
}

/** The backend setting that holds the app credentials of a provider. */
export function credentialLines(providerKey: string): string[] {
  return [
    "CONNECTOR_OAUTH_CLIENTS=",
    `  [{"provider_key":"${providerKey}",`,
    '    "client_id":"<your-client-id>",',
    '    "client_secret":"<your-client-secret>"}]',
  ];
}
