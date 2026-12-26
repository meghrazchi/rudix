"use client";

import { useState, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  deletePersonalAccount,
  getProfileCapabilities,
  signOutAllDevices,
} from "@/lib/api/profile";
import { useAuthSession } from "@/lib/use-auth-session";

// Loads when it is opened (bundle budget).
const PasswordDialog = dynamic(
  () =>
    import("@/components/user/profile/PasswordDialog").then(
      (m) => m.PasswordDialog,
    ),
  { ssr: false },
);

type RowProps = {
  title: string;
  description: string;
  /** Left out when this installation does not offer the action. */
  action?: ReactNode;
};

function Row({ title, description, action }: RowProps) {
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-4">
      <div className="min-w-0 flex-1 basis-60">
        <h3 className="text-app-ink text-sm font-medium">{title}</h3>
        <p className="text-app-ink-muted mt-0.5 text-sm">{description}</p>
      </div>
      {action}
    </li>
  );
}

type OpenDialog = "password" | "signOutAll" | "delete" | null;

/** Password, signing out and deleting the account; these apply at once. */
export function AccountSection({
  onDone,
}: {
  onDone: (message: string) => void;
}) {
  const t = useTranslations("settings.profile");
  const tAuth = useTranslations("auth");
  const router = useRouter();
  const { state, signOut } = useAuthSession();
  const can = getProfileCapabilities();
  const [dialog, setDialog] = useState<OpenDialog>(null);

  const leave = useMutation({
    mutationFn: signOut,
    onSuccess: () => router.replace("/login?reason=signed_out"),
  });
  const signOutAll = useMutation({
    mutationFn: signOutAllDevices,
    onSuccess: () => {
      setDialog(null);
      onDone(t("signedOutAll"));
    },
  });
  const remove = useMutation({
    mutationFn: deletePersonalAccount,
    onSuccess: () => router.replace("/login?reason=account_deleted"),
  });
  const close = () => {
    setDialog(null);
    signOutAll.reset();
    remove.reset();
  };

  return (
    <section aria-labelledby="profile-account">
      <h2 id="profile-account" className="text-app-ink text-base font-semibold">
        {t("signInAndAccount")}
      </h2>
      <ul className="divide-app-border border-app-border mt-2 divide-y border-b">
        <Row
          title={t("password.title")}
          description={
            can.changePasswordEnabled
              ? t("password.effect")
              : t("password.unavailable")
          }
          action={
            can.changePasswordEnabled ? (
              <Button onClick={() => setDialog("password")}>
                {t("password.change")}
              </Button>
            ) : null
          }
        />
        <Row
          title={tAuth("signOut")}
          description={t("signOutDescription")}
          action={
            <Button loading={leave.isPending} onClick={() => leave.mutate()}>
              {tAuth("signOut")}
            </Button>
          }
        />
        <Row
          title={tAuth("signOutAllDevices")}
          description={
            can.signOutAllDevicesEnabled
              ? t("signOutAllDevicesDescription")
              : t("notAvailable")
          }
          action={
            can.signOutAllDevicesEnabled ? (
              <Button onClick={() => setDialog("signOutAll")}>
                {tAuth("signOutEverywhere")}
              </Button>
            ) : null
          }
        />
        <Row
          title={t("deleteAccount")}
          description={
            can.deleteAccountEnabled
              ? t("deleteAccountDescription")
              : t("notAvailable")
          }
          action={
            can.deleteAccountEnabled ? (
              <Button variant="danger" onClick={() => setDialog("delete")}>
                {t("deleteAccountBtn")}
              </Button>
            ) : null
          }
        />
      </ul>
      {dialog === "password" ? (
        <PasswordDialog
          onClose={close}
          onChanged={() => {
            close();
            onDone(t("password.changed"));
          }}
        />
      ) : null}
      <ConfirmDialog
        open={dialog === "signOutAll"}
        title={t("confirmSignOutAll")}
        description={t("confirmSignOutAllBody")}
        confirmLabel={tAuth("signOutEverywhere")}
        destructive={false}
        pending={signOutAll.isPending}
        error={signOutAll.error ? getApiErrorMessage(signOutAll.error) : null}
        onConfirm={() => signOutAll.mutate()}
        onClose={close}
      />
      <ConfirmDialog
        open={dialog === "delete"}
        title={t("confirmDeleteAccount")}
        description={t("confirmDeleteAccountBody")}
        confirmLabel={t("confirmDeleteAccountBtn")}
        typeToConfirm={state.session?.email ?? t("deleteAccountBtn")}
        pending={remove.isPending}
        error={remove.error ? getApiErrorMessage(remove.error) : null}
        onConfirm={() => remove.mutate()}
        onClose={close}
      />
    </section>
  );
}
