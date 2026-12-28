import type { ReactNode } from "react";
import { Copy, Download, MoreHorizontal, Share2 } from "lucide-react";
import { useTranslations } from "next-intl";

import { toExportTurns } from "@/components/chat/chat-turns";
import { formatDate } from "@/components/chat/chat-format";
import type { ChatOverlaysController } from "@/components/chat/hooks/useChatOverlays";
import type { ChatSessionController } from "@/components/chat/hooks/useChatSession";
import { Popover } from "@/components/ui/Popover";
import {
  copyToClipboard,
  downloadMarkdown,
  formatTranscriptAsMarkdown,
  sanitizeFilename,
} from "@/lib/export-utils";

function MenuItem({
  icon,
  label,
  hint,
  onSelect,
}: {
  icon: ReactNode;
  label: string;
  hint: string;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={hint}
      onClick={onSelect}
      className="app-focus text-app-ink hover:bg-app-subtle flex w-full items-start gap-3 rounded-lg px-3 py-2 text-start text-sm"
    >
      <span className="text-app-ink-muted mt-0.5 shrink-0">{icon}</span>
      <span>
        <span className="block">{label}</span>
        <span className="text-app-ink-muted block text-xs">{hint}</span>
      </span>
    </button>
  );
}

/** Title of the open chat with one menu for copy, export and share. */
export function ChatHeader({
  session,
  overlays,
}: {
  session: ChatSessionController;
  overlays: ChatOverlaysController;
}) {
  const tc = useTranslations("chat.page");
  const { activeSession, activeSessionDisplayTitle, activeSessionId, thread } =
    session;
  const { setIsShareModalOpen } = overlays;
  const canExport = Boolean(activeSessionId) && thread.length > 0;

  // A new chat has nothing to name or to share yet.
  if (!activeSession && !canExport) return null;

  const transcript = () =>
    formatTranscriptAsMarkdown(
      toExportTurns(thread),
      activeSessionDisplayTitle,
    );
  const details = activeSession
    ? `${tc("messagesCount", { count: activeSession.message_count })} · ${tc(
        "updatedLabel",
        { date: formatDate(activeSession.updated_at) },
      )}`
    : undefined;

  return (
    <div className="flex h-12 shrink-0 items-center gap-2 px-4 lg:px-6">
      <h2
        title={details}
        dir="auto"
        className="text-app-ink min-w-0 flex-1 truncate text-start text-sm font-medium"
      >
        {activeSessionDisplayTitle ?? tc("untitledSession")}
      </h2>
      {canExport ? (
        <Popover
          label={tc("chatActions")}
          icon={<MoreHorizontal aria-hidden="true" className="h-5 w-5" />}
        >
          {(close) => (
            <div className="w-64 p-1">
              <MenuItem
                icon={<Copy aria-hidden="true" className="h-4 w-4" />}
                label={tc("copyTranscript")}
                hint={tc("copyTranscriptTitle")}
                onSelect={() => {
                  void copyToClipboard(transcript());
                  close();
                }}
              />
              <MenuItem
                icon={<Download aria-hidden="true" className="h-4 w-4" />}
                label={tc("exportTranscript")}
                hint={tc("exportTranscriptTitle")}
                onSelect={() => {
                  downloadMarkdown(
                    transcript(),
                    `${sanitizeFilename(activeSessionDisplayTitle ?? "chat")}.md`,
                  );
                  close();
                }}
              />
              <MenuItem
                icon={<Share2 aria-hidden="true" className="h-4 w-4" />}
                label={tc("shareSession")}
                hint={tc("shareSessionTitle")}
                onSelect={() => {
                  setIsShareModalOpen(true);
                  close();
                }}
              />
            </div>
          )}
        </Popover>
      ) : null}
    </div>
  );
}
