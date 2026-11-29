import { NextIntlClientProvider } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { loadMessages, pickMessages } from "@/i18n/messages";
import { ACCOUNT_NAMESPACES, PUBLIC_NAMESPACES } from "@/i18n/namespaces";
import { isValidLocale } from "@/i18n/routing";

// Signed-out account pages (0.9.0, R09-01): forgot/reset password, email
// verification, invitation acceptance. Nested providers do not merge
// messages, so this provider carries the public namespaces plus
// ACCOUNT_NAMESPACES; marketing pages never ship the account strings.
export default async function AccountLayout({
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
    ...ACCOUNT_NAMESPACES,
  ]);
  return (
    <NextIntlClientProvider locale={locale} messages={messages}>
      {children}
    </NextIntlClientProvider>
  );
}
