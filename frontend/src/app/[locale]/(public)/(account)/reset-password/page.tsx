import type { Metadata } from "next";

import { ResetPasswordForm } from "@/components/account/ResetPasswordForm";

import { ACCOUNT_PAGE_METADATA } from "../account-metadata";

export const metadata: Metadata = {
  ...ACCOUNT_PAGE_METADATA,
  title: "Choose a new password",
};

export default function ResetPasswordPage() {
  return <ResetPasswordForm />;
}
