import type { Metadata } from "next";

import { VerifyEmailView } from "@/components/account/VerifyEmailView";

import { ACCOUNT_PAGE_METADATA } from "../account-metadata";

export const metadata: Metadata = {
  ...ACCOUNT_PAGE_METADATA,
  title: "Confirm your email address",
};

export default function VerifyEmailPage() {
  return <VerifyEmailView />;
}
