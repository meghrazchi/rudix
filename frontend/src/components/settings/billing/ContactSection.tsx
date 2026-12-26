"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Details } from "@/components/admin/insights/Details";
import { Section } from "@/components/admin/insights/Section";
import { SectionState } from "@/components/ui/SectionState";
import { getBillingContact, type BillingContact } from "@/lib/api/billing";
import { queryKeys } from "@/lib/api/query";

const addressOf = (contact: BillingContact) =>
  [
    contact.address_line1,
    contact.address_line2,
    [contact.postal_code, contact.city].filter(Boolean).join(" "),
    contact.state,
    contact.country,
  ]
    .filter(Boolean)
    .join(", ");

/** Who receives the invoices; changed at the payment provider. */
export function ContactSection({
  withoutProvider,
}: {
  withoutProvider: boolean;
}) {
  const t = useTranslations("settings.billing.contact");
  const query = useQuery({
    queryKey: queryKeys.billing.contact,
    queryFn: getBillingContact,
    retry: false,
  });
  const contact = query.data;
  return (
    <Section
      title={t("title")}
      description={withoutProvider ? undefined : t("note")}
    >
      <SectionState
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {contact ? (
          <Details
            items={[
              { label: t("name"), value: contact.name },
              { label: t("email"), value: contact.email },
              { label: t("address"), value: addressOf(contact) },
            ]}
          />
        ) : null}
      </SectionState>
    </Section>
  );
}
