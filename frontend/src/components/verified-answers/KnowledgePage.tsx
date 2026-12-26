"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { useTranslations } from "next-intl";

import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { CreateVerifiedAnswerModal } from "@/components/verified-answers/CreateVerifiedAnswerModal";
import { KnowledgeCardList } from "@/components/verified-answers/KnowledgeCardList";
import { answerAccess } from "@/components/verified-answers/verified-answers-format";
import { usePermissions } from "@/lib/use-permissions";

/** Answers the team has verified, to look up or use again. */
export function KnowledgePage() {
  const t = useTranslations("verifiedAnswers");
  const tNav = useTranslations("nav.items.savedAnswers");
  const { isWriter } = answerAccess(usePermissions().role);
  const [showCreate, setShowCreate] = useState(false);

  return (
    <ListTemplate
      title={tNav("label")}
      description={tNav("description")}
      actions={
        isWriter ? (
          <Button
            variant="primary"
            icon={<Plus aria-hidden="true" className="h-4 w-4" />}
            onClick={() => setShowCreate(true)}
          >
            {t("newAnswer")}
          </Button>
        ) : null
      }
      overlay={
        showCreate ? (
          <CreateVerifiedAnswerModal
            mode={{ kind: "manual" }}
            onClose={() => setShowCreate(false)}
            invalidateKey={["verified-answers"]}
          />
        ) : null
      }
    >
      <KnowledgeCardList defaultStatus="published" showStatusFilter={false} />
    </ListTemplate>
  );
}
