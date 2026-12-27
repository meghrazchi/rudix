"use client";

import { useTranslations } from "next-intl";

import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";

/** An unknown address inside the signed-in app: one line and one way on. */
export function AppNotFoundPage() {
  const t = useTranslations("errors");
  return (
    <PageContainer>
      <PageHeader
        title={t("pageNotFound")}
        description={t("pageNotFoundDescription")}
      />
      <Button href="/chat" variant="primary">
        {t("routeBoundary.backToDashboard")}
      </Button>
    </PageContainer>
  );
}
