"use client";

import { useTranslations } from "next-intl";

import { objectEntries } from "@/components/workspace/tasks/task-format";
import type { AgentRunDetailResponse } from "@/lib/api/agent";

function text(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

/** The stored outcome holds only a placeholder; the last step has the text. */
function answerText(run: AgentRunDetailResponse): string | null {
  const answer = text((run.outcome as Record<string, unknown> | null)?.answer);
  if (!answer?.startsWith("<redacted:")) return answer;
  return text(run.steps.at(-1)?.outputs?.response);
}

/** The answer with its sources; nothing as long as there is none. */
export function TaskAnswer({ run }: { run: AgentRunDetailResponse }) {
  const t = useTranslations("agentWorkspace");
  const outcome = (run.outcome ?? {}) as Record<string, unknown>;
  const answer = answerText(run);
  const citations = (
    Array.isArray(outcome.citations) ? outcome.citations : []
  ) as Record<string, unknown>[];
  const confidence = objectEntries(
    outcome.confidence as Record<string, unknown> | undefined,
  );

  if (outcome.not_found === true) {
    return (
      <section>
        <h3 className="text-app-ink font-medium">{t("noAnswer.title")}</h3>
        <p className="text-app-ink-muted mt-1 text-sm">
          {t("noAnswer.description")}
        </p>
      </section>
    );
  }
  if (!answer) return null;
  return (
    <section>
      <h3 className="text-app-ink font-medium">{t("finalAnswer")}</h3>
      <p className="text-app-ink mt-2 max-w-3xl leading-7 whitespace-pre-wrap">
        {answer}
      </p>
      {confidence.length > 0 ? (
        <p className="text-app-ink-subtle mt-2 flex flex-wrap gap-x-4 text-sm">
          {confidence.map(([name, value]) => (
            <bdi key={name}>
              {name}: {value}
            </bdi>
          ))}
        </p>
      ) : null}
      {citations.length > 0 ? (
        <>
          <h4 className="text-app-ink mt-5 text-sm font-medium">
            {t("citations", { count: citations.length })}
          </h4>
          <ol className="mt-2 space-y-2 text-sm">
            {citations.map((citation, index) => {
              const snippet = text(citation.snippet);
              return (
                <li key={index} className="flex gap-2">
                  <span className="text-app-ink-subtle shrink-0">
                    [{index + 1}]
                  </span>
                  <div className="min-w-0">
                    <p className="text-app-ink">
                      <bdi>
                        {text(citation.title) ??
                          text(citation.document_id) ??
                          t("source", { number: index + 1 })}
                      </bdi>
                    </p>
                    {snippet ? (
                      <p className="text-app-ink-muted line-clamp-2">
                        <bdi>{snippet}</bdi>
                      </p>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ol>
        </>
      ) : null}
    </section>
  );
}
