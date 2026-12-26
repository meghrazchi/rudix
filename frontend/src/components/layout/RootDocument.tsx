import { NextIntlClientProvider } from "next-intl";
import Script from "next/script";
import type { ReactNode } from "react";

import { AppQueryProvider } from "@/components/providers/AppQueryProvider";
import { ConsentProvider } from "@/components/consent/ConsentProvider";
import { CookieConsentBanner } from "@/components/consent/CookieConsentBanner";
import { WebVitalsReporter } from "@/components/observability/WebVitalsReporter";
import { getFrontendRuntimeConfigErrors } from "@/lib/runtime-config";
import { runtimeConfigSource } from "@/lib/public-env";
import { getHtmlLang } from "@/lib/i18n-format";
import type { SupportedLocale } from "@/i18n/routing";
import { getLocaleDirection } from "@/i18n/direction";

import "@fontsource-variable/inter";
import "@fontsource-variable/vazirmatn";
import "@/app/globals.css";

type RootDocumentProps = {
  locale: SupportedLocale;
  messages: Record<string, unknown>;
  children: ReactNode;
  /** The signed-in app is light only (ADR 0001); public pages leave this out. */
  appTheme?: "light";
};

/**
 * The `<html>` document shared by both root layouts (R07-01): `app/[locale]`
 * (prerendered public pages) and `app/(app)` (the signed-in app). It holds
 * the only `NextIntlClientProvider`; callers pass the picked messages.
 */
export function RootDocument({
  locale,
  messages,
  children,
  appTheme,
}: RootDocumentProps) {
  const runtimeConfigErrors = getFrontendRuntimeConfigErrors();

  return (
    <html
      lang={getHtmlLang(locale)}
      dir={getLocaleDirection(locale)}
      className="h-full antialiased"
      data-app-theme={appTheme}
    >
      {/* Rendered by the root layouts, where <head> is the App Router way. */}
      {/* Request mode only (R08-11): load the request-time public values
          before any app module runs. The tag is static, so pages stay
          prerendered. Build mode keeps the empty head, so its HTML and RSC
          payload stay exactly as before. */}
      {runtimeConfigSource() === "request" ? (
        // eslint-disable-next-line @next/next/no-head-element
        <head>
          {/* anchor: A2 head */}
          {/* The App Router allows beforeInteractive in a root layout (this
              document is rendered by both); the lint rule predates it. */}
          {/* eslint-disable-next-line @next/next/no-before-interactive-script-outside-document */}
          <Script src="/runtime-config.js" strategy="beforeInteractive" />
        </head>
      ) : (
        // eslint-disable-next-line @next/next/no-head-element
        <head>{/* anchor: A2 head */}</head>
      )}
      <body className="flex min-h-full flex-col">
        <NextIntlClientProvider locale={locale} messages={messages}>
          {runtimeConfigErrors.length > 0 ? (
            <ConfigErrorBanner errors={runtimeConfigErrors} />
          ) : (
            <AppQueryProvider>
              <ConsentProvider>
                {children}
                <CookieConsentBanner />
                {/* anchor: A2 body */}
                <WebVitalsReporter />
              </ConsentProvider>
            </AppQueryProvider>
          )}
        </NextIntlClientProvider>
      </body>
    </html>
  );
}

function ConfigErrorBanner({ errors }: { errors: string[] }) {
  return (
    <main className="bg-app-canvas flex min-h-screen items-center justify-center px-6 py-10">
      <section className="border-app-border bg-app-surface w-full max-w-2xl rounded-lg border p-8">
        <p className="text-app-ink-muted mb-2 text-sm font-medium">
          Rudix startup check
        </p>
        <h1 className="text-app-ink text-2xl font-semibold">
          Frontend configuration is incomplete
        </h1>
        <p className="text-app-ink-muted mt-3 text-sm">
          Required public environment values are missing or invalid. Update your
          frontend environment file and restart the app.
        </p>
        <ul className="text-app-ink-muted mt-4 list-disc space-y-1 pl-5 text-sm">
          {errors.map((error) => (
            <li key={error}>{error}</li>
          ))}
        </ul>
      </section>
    </main>
  );
}
