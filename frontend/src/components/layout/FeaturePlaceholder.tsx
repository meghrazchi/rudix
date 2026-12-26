import Link from "next/link";

type FeaturePlaceholderProps = {
  title: string;
  summary: string;
  hints: string[];
};

export function FeaturePlaceholder({
  title,
  summary,
  hints,
}: FeaturePlaceholderProps) {
  return (
    <div className="px-4 py-6 lg:px-8 lg:py-8">
      <section className="border-app-border bg-app-surface mb-6 rounded-lg border p-6">
        <p className="text-app-accent mb-2 text-xs font-semibold tracking-[0.15em] uppercase">
          Rudix Product Surface
        </p>
        <h2 className="text-app-ink mb-2 text-2xl font-semibold">{title}</h2>
        <p className="text-app-ink-muted text-sm">{summary}</p>
      </section>

      <section className="border-app-border bg-app-surface rounded-lg border p-6">
        <h3 className="text-app-ink-muted mb-3 text-sm font-semibold tracking-wide uppercase">
          Foundational Behaviors
        </h3>
        <ul className="text-app-ink-muted space-y-2 text-sm">
          {hints.map((hint) => (
            <li key={hint} className="bg-app-subtle rounded-lg px-3 py-2">
              {hint}
            </li>
          ))}
        </ul>
        <p className="text-app-ink-muted mt-4 text-sm">
          Need the current pipeline implementation? Open{" "}
          <Link
            href="/rag-pipeline"
            className="text-app-accent font-semibold underline decoration-[#bbb5e5]"
          >
            Pipeline Explorer
          </Link>
          .
        </p>
      </section>
    </div>
  );
}
