import { IssuesPage } from "@/components/protect/IssuesPage";

/** Target of the links in notifications and emails. */
export default async function ProtectIssueRoutePage({
  params,
}: {
  params: Promise<{ issueId: string }>;
}) {
  return <IssuesPage initialIssueId={(await params).issueId} />;
}
