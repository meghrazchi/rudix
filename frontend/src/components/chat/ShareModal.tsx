"use client";

import { useTranslations } from "next-intl";

import { ShareLinksDialog } from "@/components/chat/ShareLinksDialog";
import {
  createChatShare,
  listChatShares,
  revokeChatShare,
} from "@/lib/api/shares";

type Props = {
  sessionId: string;
  sessionTitle?: string | null;
  onClose: () => void;
};

export function ShareModal({ sessionId, sessionTitle, onClose }: Props) {
  const t = useTranslations("chat.share.sessionModal");
  return (
    <ShareLinksDialog
      title={t("title")}
      description={sessionTitle?.trim() || t("untitled")}
      notice={t("notice")}
      emptyText={t("noActive")}
      path="/chat/shared"
      queryKey={["chat", "shares", sessionId]}
      list={() => listChatShares(sessionId)}
      create={(expires_in_hours) =>
        createChatShare(sessionId, { expires_in_hours })
      }
      revoke={(shareId) => revokeChatShare(sessionId, shareId)}
      onClose={onClose}
    />
  );
}
