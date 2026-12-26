import {
  formatDate,
  timelineStepClass,
  timelineStepGlyph,
} from "@/components/documents/detail/detail-format";
import type { TimelineStep } from "@/components/documents/detail/detail-lifecycle";
import type { DocumentDetailTranslator } from "@/components/documents/detail/useDocumentDetailMutations";

/** Lifecycle timeline side panel. */
export function DocumentLifecycleTimeline({
  td,
  lifecycle,
}: {
  td: DocumentDetailTranslator;
  lifecycle: TimelineStep[];
}) {
  return (
    <section>
      <h3 className="text-app-ink mb-3 text-base font-semibold">
        {td("lifecycleTitle")}
      </h3>
      <ol className="relative space-y-3">
        <div className="bg-app-muted absolute start-[11px] top-1 bottom-1 w-[2px]" />
        {lifecycle.map((step) => (
          <li key={step.key} className="relative z-10 flex items-start gap-3">
            <span
              className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold ${timelineStepClass(step.state)}`}
            >
              {timelineStepGlyph(step.state)}
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-app-ink text-sm font-semibold">
                  {step.label}
                </p>
                <p className="text-app-ink-muted text-xs">
                  {step.timestamp ? formatDate(step.timestamp) : "-"}
                </p>
              </div>
              <p className="text-app-ink-muted mt-0.5 text-xs">
                {step.description}
              </p>
              {step.logs.slice(0, 1).map((line, index) => (
                <p
                  key={`${step.key}-timeline-${index}`}
                  className="text-app-ink-muted mt-1 text-xs break-words"
                >
                  {line}
                </p>
              ))}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
