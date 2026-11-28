import { NextIntlClientProvider } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { loadMessages, pickMessages } from "@/i18n/messages";
import { PUBLIC_NAMESPACES } from "@/i18n/namespaces";
import { isValidLocale } from "@/i18n/routing";

// 0.9.0 (R09-02): the sign-in page also ships `authMfa` for its second step
// (challenge and required enrolment). Nested providers do not merge
// messages, so this one carries the public namespaces as well; marketing
// pages never ship the MFA strings.
export default async function LoginLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  if (!isValidLocale(locale)) {
    notFound();
  }
  setRequestLocale(locale);
  const messages = pickMessages(await loadMessages(locale), [
    ...PUBLIC_NAMESPACES,
    "authMfa",
  ]);
  return (
    <NextIntlClientProvider locale={locale} messages={messages}>
      {children}
    </NextIntlClientProvider>
  );
}
