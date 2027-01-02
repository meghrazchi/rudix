import {
  SOURCE_TOKEN_PATTERN,
  withSourceTokens,
} from "@/components/chat/rich-answer/source-tokens";
import type { ChatCitationResponse } from "@/lib/api/chat";
import type { WorkflowReportSection } from "@/lib/api/agent";

/** The text of a section with its sources as "[1][2]". */
function numberedBody(section: WorkflowReportSection, count: number): string {
  if (!section.sentence_sources) return section.body;
  return withSourceTokens(section.body, section.sentence_sources, count)
    .replace(SOURCE_TOKEN_PATTERN, (_, numbers: string) =>
      numbers
        .split(",")
        .map((number) => `[${number}]`)
        .join(""),
    )
    .replaceAll("\u00A0[", " [");
}

export type ReportText = {
  title: string;
  sourcesTitle: string;
  sectionTitle: (section: WorkflowReportSection) => string;
  sourceTitle: (citation: ChatCitationResponse, index: number) => string;
};

/** The report as Markdown, with the same source numbers as on the page. */
export function reportMarkdown(
  sections: WorkflowReportSection[],
  citations: ChatCitationResponse[],
  text: ReportText,
): string {
  const parts = [
    `# ${text.title}`,
    ...sections
      .filter((section) => !section.not_found)
      .map(
        (section) =>
          `## ${text.sectionTitle(section)}\n\n${numberedBody(section, citations.length)}`,
      ),
  ];
  if (citations.length > 0) {
    const list = citations.map(
      (citation, index) => `${index + 1}. ${text.sourceTitle(citation, index)}`,
    );
    parts.push(`## ${text.sourcesTitle}\n\n${list.join("\n")}`);
  }
  return `${parts.join("\n\n")}\n`;
}
