"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { useEmailLabels } from "@/components/admin/email/email-labels";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import {
  sendTestEmail,
  type EmailEventType,
  type EmailLanguage,
} from "@/lib/api/admin-email";
import { apiErrorCode } from "@/lib/api/bots";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

const schema = z.object({
  recipient_email: z.string().trim().email().max(255),
  template_name: z.string().min(1),
  subject: z.string().trim().min(1).max(512),
});
type Values = z.infer<typeof schema>;

const FORM_ID = "email-test";
// The server logs an account email under its own type; this one stands for all others.
const TEST_EVENT_TYPE: EmailEventType = "invite_received";

/** Sends one message, to check that email arrives. */
export function TestSendDialog({
  templates,
  restrictedToSelf,
  defaultRecipient,
  onClose,
}: {
  templates: readonly string[];
  /** In production only the own address may receive a test. */
  restrictedToSelf: boolean;
  defaultRecipient: string;
  onClose: () => void;
}) {
  const t = useTranslations("adminEmail.testSend");
  const { templateLabel } = useEmailLabels();
  const language = useLocale() as EmailLanguage;
  const queryClient = useQueryClient();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      recipient_email: defaultRecipient,
      template_name: templates[0],
      subject: t("defaultSubject"),
    },
  });
  const send = useMutation({
    mutationFn: (values: Values) =>
      sendTestEmail({
        ...values,
        event_type: TEST_EVENT_TYPE,
        language,
        context: {},
      }),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: queryKeys.adminEmail.all }),
  });
  const { errors } = form.formState;
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title")}
      description={t("help")}
      footer={
        <>
          <Button onClick={onClose}>{t("close")}</Button>
          <Button
            type="submit"
            form={FORM_ID}
            variant="primary"
            loading={send.isPending}
          >
            {t("send")}
          </Button>
        </>
      }
    >
      <form
        id={FORM_ID}
        noValidate
        aria-label={t("title")}
        className="space-y-4"
        onSubmit={form.handleSubmit((values) => send.mutate(values))}
      >
        <Field
          label={t("recipient")}
          hint={restrictedToSelf ? t("restrictedNotice") : undefined}
          error={errors.recipient_email ? t("invalidEmail") : null}
        >
          <Input
            type="email"
            readOnly={restrictedToSelf}
            {...form.register("recipient_email")}
          />
        </Field>
        <Field label={t("template")}>
          <Select {...form.register("template_name")}>
            {templates.map((name) => (
              <option key={name} value={name}>
                {templateLabel(name)}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label={t("subject")}
          error={errors.subject ? t("subjectNeeded") : null}
        >
          <Input {...form.register("subject")} />
        </Field>
        {send.data ? (
          <p
            role="status"
            className={
              send.data.sent
                ? "text-app-success text-sm"
                : "text-app-danger text-sm"
            }
          >
            {t(send.data.sent ? "sent" : "notSent", {
              provider: send.data.provider,
            })}
          </p>
        ) : null}
        {send.error ? (
          <p role="alert" className="text-app-danger text-sm">
            {apiErrorCode(send.error) === "test_send_recipient_restricted"
              ? t("restrictedError")
              : getApiErrorMessage(send.error)}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
