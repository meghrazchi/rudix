"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";

const AdminSSOPage = dynamic(
  () =>
    import("@/components/admin/AdminSSOPage").then(
      (module) => module.AdminSSOPage,
    ),
  { loading: ConsoleLoading },
);
const AdminSCIMPage = dynamic(
  () =>
    import("@/components/admin/AdminSCIMPage").then(
      (module) => module.AdminSCIMPage,
    ),
  { loading: ConsoleLoading },
);

/** SAML sign-in, automatic accounts and verified domains. */
export function SignInPage() {
  return (
    <ConsoleTabs
      page="sso"
      tabs={[
        { id: "saml", content: <AdminSSOPage /> },
        { id: "provisioning", content: <AdminSCIMPage /> },
      ]}
    />
  );
}
