"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ArrowUp, Settings2, Square } from "lucide-react";
import Link from "next/link";

import { ChatComposerCommands } from "@/components/chat/ChatComposerCommands";
import { formatDate } from "@/components/chat/chat-format";
import {
  SourceScopeSelector,
  type ScopeListPaging,
  type SourceScopeMode,
} from "@/components/chat/SourceScopeSelector";
import { IconButton } from "@/components/ui/IconButton";
import { getLocaleDirection } from "@/i18n/direction";

/** The question field, for actions elsewhere that put the cursor in it. */
export const COMPOSER_INPUT_ID = "chat-composer-input";

type AnswerLanguageMode =
  | "auto"
  | "same_as_question"
  | "en"
  | "de"
  | "es"
  | "fr";

type ScopeCollection = {
  collection_id: string;
  name: string;
  description: string | null;
};

type ScopeConnectorSource = {
  id: string;
  label: string;
};

type ScopeConnectorConnection = {
  id: string;
  display_name: string;
  provider_key?: string;
  provider_label: string;
  auth_config?: Record<string, unknown>;
  external_account_id: string | null;
  provider?: { display_name: string } | null;
  rootChips?: ScopeConnectorSource[];
};

type ScopeDocument = {
  document_id: string;
  filename: string;
  chunk_count: number;
  updated_at: string | null;
};

type ChatComposerProps = {
  agenticChatEnabled: boolean;
  agenticMode: boolean;
  answerLanguage: AnswerLanguageMode;
  disabled: boolean;
  hasConnectorScopeSelection: boolean;
  hasAvailableDocuments: boolean;
  isCollectionsLoading: boolean;
  isConnectorsLoading: boolean;
  isDocumentsLoading: boolean;
  indexedDocuments: ScopeDocument[];
  totalIndexedDocuments: number;
  maxTopK: number;
  minTopK: number;
  question: string;
  requiresUploadedDocuments: boolean;
  rerank: boolean;
  scopeMode: SourceScopeMode;
  scopeWarning: string | null;
  selectedCollectionIds: string[];
  selectedConnectorConnectionIds: string[];
  selectedProviderSourceIds: string[];
  selectedDocumentIds: string[];
  collections: ScopeCollection[];
  connectorConnections: ScopeConnectorConnection[];
  onToggleCollection: (collectionId: string) => void;
  onToggleConnectorConnection: (connectionId: string) => void;
  onToggleDocument: (documentId: string) => void;
  onToggleProviderSource: (providerSourceId: string) => void;
  /** Server-side collection search and load-more state for the scope menu. */
  onCollectionSearchQueryChange?: (value: string) => void;
  documentsPaging?: ScopeListPaging;
  collectionsPaging?: ScopeListPaging;
  setAgenticMode: (value: boolean) => void;
  setAnswerLanguage: (value: AnswerLanguageMode) => void;
  setDocumentSearchQuery: (value: string) => void;
  setQuestion: (value: string) => void;
  setRerank: (value: boolean) => void;
  setScopeMode: (value: SourceScopeMode) => void;
  setTopK: (value: number) => void;
  submitButtonLabel: string;
  topK: number;
  isGenerating?: boolean;
  onStop?: () => void;
  onSubmit: () => void;
};

const SEND_BUTTON_CLASS =
  "app-focus ms-auto inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-app-accent text-app-on-accent transition-colors hover:bg-app-accent-hover disabled:cursor-not-allowed disabled:bg-app-muted disabled:text-app-ink-subtle";

const COMPOSER_TEXTAREA_LINE_HEIGHT_PX = 24;
const COMPOSER_TEXTAREA_VERTICAL_PADDING_PX = 24;
const COMPOSER_TEXTAREA_MAX_LINES = 10;

function getComposerTextareaHeight(value: string): number {
  const lineCount = Math.max(
    1,
    Math.min(COMPOSER_TEXTAREA_MAX_LINES, value.split(/\r\n|\r|\n/).length),
  );
  return (
    lineCount * COMPOSER_TEXTAREA_LINE_HEIGHT_PX +
    COMPOSER_TEXTAREA_VERTICAL_PADDING_PX
  );
}

export function ChatComposer({
  agenticChatEnabled,
  agenticMode,
  answerLanguage,
  disabled,
  hasConnectorScopeSelection,
  hasAvailableDocuments,
  isCollectionsLoading,
  isConnectorsLoading,
  isDocumentsLoading,
  maxTopK,
  minTopK,
  question,
  requiresUploadedDocuments,
  rerank,
  scopeMode,
  scopeWarning,
  selectedCollectionIds,
  selectedConnectorConnectionIds,
  selectedProviderSourceIds,
  selectedDocumentIds,
  setAgenticMode,
  setAnswerLanguage,
  setDocumentSearchQuery,
  setQuestion,
  setRerank,
  setScopeMode,
  setTopK,
  submitButtonLabel,
  collections,
  connectorConnections,
  indexedDocuments,
  totalIndexedDocuments,
  onToggleCollection,
  onToggleConnectorConnection,
  onToggleDocument,
  onToggleProviderSource,
  onCollectionSearchQueryChange,
  documentsPaging,
  collectionsPaging,
  topK,
  isGenerating = false,
  onStop,
  onSubmit,
}: ChatComposerProps) {
  const locale = useLocale();
  const localeDirection = getLocaleDirection(locale);
  const t = useTranslations("chat.composer");
  const tPage = useTranslations("chat.page");
  const settingsPanelRef = useRef<HTMLDivElement | null>(null);
  const [isAdditionalSettingsOpen, setIsAdditionalSettingsOpen] =
    useState(false);
  const [settingsOpenBelow, setSettingsOpenBelow] = useState(false);

  const composerTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const scopeSelectorLabel = useMemo(() => {
    if (scopeMode === "none") {
      return t("scopeNoRag");
    }
    if (scopeMode === "collection") {
      const label =
        selectedCollectionIds.length > 0
          ? tPage("scopeCollectionsSelected", {
              n: selectedCollectionIds.length,
            })
          : t("scopeCollection");
      return label;
    }
    if (scopeMode === "connectors") {
      const label =
        selectedConnectorConnectionIds.length +
          selectedProviderSourceIds.length >
        0
          ? tPage("connectorSourcesSelected", {
              count:
                selectedConnectorConnectionIds.length +
                selectedProviderSourceIds.length,
            })
          : t("scopeConnectors");
      return label;
    }
    if (scopeMode === "documents") {
      const label =
        selectedDocumentIds.length > 0
          ? tPage("documentsSelected", { count: selectedDocumentIds.length })
          : tPage("selectDocuments");
      return label;
    }
    return tPage("scopeAllDocuments", { count: totalIndexedDocuments });
  }, [
    selectedCollectionIds.length,
    selectedConnectorConnectionIds.length,
    selectedProviderSourceIds.length,
    selectedDocumentIds.length,
    totalIndexedDocuments,
    scopeMode,
    t,
    tPage,
  ]);

  useEffect(() => {
    if (!isAdditionalSettingsOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!settingsPanelRef.current?.contains(event.target as Node)) {
        setIsAdditionalSettingsOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setIsAdditionalSettingsOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [isAdditionalSettingsOpen]);

  useLayoutEffect(() => {
    // The textarea is always rendered, so the ref is set before layout effects.
    const textarea = composerTextareaRef.current!;

    // Rows for the typed line breaks, more when long lines wrap.
    const maxHeight =
      COMPOSER_TEXTAREA_MAX_LINES * COMPOSER_TEXTAREA_LINE_HEIGHT_PX +
      COMPOSER_TEXTAREA_VERTICAL_PADDING_PX;
    textarea.style.height = "auto";
    const nextHeight = Math.min(
      maxHeight,
      Math.max(getComposerTextareaHeight(question), textarea.scrollHeight),
    );
    textarea.style.height = `${nextHeight}px`;
    textarea.style.overflowY = nextHeight >= maxHeight ? "auto" : "hidden";
  }, [question]);

  const needsDocuments = requiresUploadedDocuments && !hasAvailableDocuments;

  return (
    <div dir={localeDirection} className="shrink-0 px-4 pb-3 lg:px-6">
      <div className="relative mx-auto max-w-[720px]">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit();
          }}
          className="border-app-border-control bg-app-surface focus-within:border-app-accent focus-within:outline-app-accent rounded-xl border focus-within:outline-1"
        >
          <textarea
            ref={composerTextareaRef}
            id={COMPOSER_INPUT_ID}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              // Enter sends; Shift+Enter and an open input method do not.
              if (
                event.key === "Enter" &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing
              ) {
                event.preventDefault();
                if (!disabled && !isGenerating) onSubmit();
              }
            }}
            rows={1}
            placeholder={t("placeholder")}
            aria-label={t("placeholder")}
            disabled={needsDocuments}
            lang={locale}
            dir={question.trim() ? "auto" : localeDirection}
            className="rudix-chat-scrollbar text-app-ink placeholder:text-app-ink-subtle block w-full resize-none overflow-hidden border-none bg-transparent px-4 py-3 text-start text-base outline-none [unicode-bidi:plaintext] placeholder:text-start focus:ring-0 disabled:cursor-not-allowed"
          />
          <div ref={settingsPanelRef} className="flex items-center gap-1 p-2">
            <SourceScopeSelector
              triggerLabel={scopeSelectorLabel}
              labels={{
                triggerAriaLabel: t("scopeAriaLabel"),
                scopeAllDocuments: t("scopeAllDocuments"),
                scopeCollection: t("scopeCollection"),
                scopeConnectors: t("scopeConnectors"),
                scopeNoRag: t("scopeNoRag"),
                selectDocuments: tPage("selectDocuments"),
                documentSearchPlaceholder: tPage("contextSearchPlaceholder"),
                selectCollections: t("selectCollections"),
                selectConnectors: t("selectConnectors"),
                loadingDocuments: tPage("loadingDocuments"),
                loadingCollections: t("loadingCollections"),
                loadingConnectors: tPage("loadingConnectors"),
                noDocumentsAvailable: tPage("noDocumentsAvailable"),
                noDocumentsMatch: tPage("noDocumentsMatch"),
                noCollections: tPage("noCollections"),
                noConnectors: tPage("noConnectors"),
                documentSelected: tPage("documentSelected"),
                documentSelect: tPage("documentSelect"),
                allDocumentsHint: t("scopeAllDocumentsHint"),
                cancel: tPage("cancel"),
                apply: tPage("apply"),
              }}
              scopeMode={scopeMode}
              onScopeModeChange={setScopeMode}
              selectedCollectionIds={selectedCollectionIds}
              selectedConnectorConnectionIds={selectedConnectorConnectionIds}
              selectedProviderSourceIds={selectedProviderSourceIds}
              selectedDocumentIds={selectedDocumentIds}
              collections={collections}
              connectorConnections={connectorConnections}
              indexedDocuments={indexedDocuments}
              isCollectionsLoading={isCollectionsLoading}
              isConnectorsLoading={isConnectorsLoading}
              isDocumentsLoading={isDocumentsLoading}
              onToggleCollection={onToggleCollection}
              onToggleConnectorConnection={onToggleConnectorConnection}
              onToggleProviderSource={onToggleProviderSource}
              onToggleDocument={onToggleDocument}
              onDocumentSearchQueryChange={setDocumentSearchQuery}
              onCollectionSearchQueryChange={onCollectionSearchQueryChange}
              documentsPaging={documentsPaging}
              collectionsPaging={collectionsPaging}
              getDocumentSubtitle={(document) =>
                document.updated_at
                  ? tPage("documentChunks", {
                      count: document.chunk_count,
                      date: formatDate(document.updated_at),
                    })
                  : t("documentParts", { count: document.chunk_count })
              }
            />
            <IconButton
              label={t("additionalSettings")}
              icon={<Settings2 aria-hidden="true" className="h-4 w-4" />}
              aria-expanded={isAdditionalSettingsOpen}
              onClick={(event) => {
                // A new chat has its composer in the middle of the page.
                const { top, bottom } =
                  event.currentTarget.getBoundingClientRect();
                setSettingsOpenBelow(window.innerHeight - bottom > top);
                setIsAdditionalSettingsOpen((previous) => !previous);
              }}
            />
            {isAdditionalSettingsOpen ? (
              <ChatComposerCommands
                side={settingsOpenBelow ? "below" : "above"}
                topK={topK}
                minTopK={minTopK}
                maxTopK={maxTopK}
                setTopK={setTopK}
                answerLanguage={answerLanguage}
                setAnswerLanguage={setAnswerLanguage}
                rerank={rerank}
                setRerank={setRerank}
                agenticChatEnabled={agenticChatEnabled}
                agenticMode={agenticMode}
                setAgenticMode={setAgenticMode}
                hasConnectorScopeSelection={hasConnectorScopeSelection}
              />
            ) : null}
            {isGenerating ? (
              <button
                type="button"
                onClick={onStop}
                aria-label={t("stopGenerating")}
                title={t("stopGenerating")}
                className={SEND_BUTTON_CLASS}
              >
                <Square
                  aria-hidden="true"
                  className="h-3.5 w-3.5 fill-current"
                />
              </button>
            ) : (
              <button
                type="submit"
                disabled={disabled}
                aria-label={submitButtonLabel}
                title={submitButtonLabel}
                className={SEND_BUTTON_CLASS}
              >
                <ArrowUp aria-hidden="true" className="h-4 w-4" />
              </button>
            )}
          </div>
        </form>

        {scopeWarning ? (
          <p role="status" className="text-app-warning mt-2 text-sm">
            {scopeWarning}
          </p>
        ) : null}
        {needsDocuments ? (
          <p className="text-app-ink-muted mt-3 text-center text-sm">
            <span>{t("chatDisabled")}</span>{" "}
            <span>{t("chatDisabledHint")}</span>{" "}
            <Link
              href="/documents"
              className="app-focus text-app-accent rounded font-medium hover:underline"
            >
              {t("addDocuments")}
            </Link>
          </p>
        ) : (
          <p className="text-app-ink-subtle mt-2 text-center text-xs">
            {t("disclaimer")}
          </p>
        )}
      </div>
    </div>
  );
}
