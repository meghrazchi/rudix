import type { Metadata } from "next";

import { AcceptInviteView } from "@/components/account/AcceptInviteView";

import { ACCOUNT_PAGE_METADATA } from "../account-metadata";

export const metadata: Metadata = {
  ...ACCOUNT_PAGE_METADATA,
  title: "Accept your invite",
};

export default function AcceptInvitePage() {
  return <AcceptInviteView />;
}
