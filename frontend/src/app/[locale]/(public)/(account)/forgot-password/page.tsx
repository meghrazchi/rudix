import type { Metadata } from "next";

import { ForgotPasswordForm } from "@/components/account/ForgotPasswordForm";

import { ACCOUNT_PAGE_METADATA } from "../account-metadata";

export const metadata: Metadata = {
  ...ACCOUNT_PAGE_METADATA,
  title: "Reset your password",
};

export default function ForgotPasswordPage() {
  return <ForgotPasswordForm />;
}
