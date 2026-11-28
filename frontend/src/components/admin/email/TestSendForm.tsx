"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { AdminQueryError } from "@/components/admin/bots/AdminQueryError";
import {
  CARD_CLASS,
  CARD_TITLE_CLASS,
  HELP_TEXT_CLASS,
  INPUT_CLASS,
  LABEL_CLASS,
  PRIMARY_BUTTON_CLASS,
} from "@/components/admin/bots/styles";
import { sendTestEmail, type EmailEventType } from "@/lib/api/admin-email";
import { apiErrorCode } from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";

export const testSendSchema = z.object({
  recipient_email: z.string().trim().email().max(255),
  template_name: z.string().min(1),
  subject: z.string().trim().min(1).max(512),
});

type TestSendValues = z.infer<typeof testSendSchema>;

// The test message is logged under one event type; invites have a template for every field.
const TEST_EVENT_TYPE: EmailEventType = "invite_received";

export function TestSendForm({
  templates,
  restrictedToSelf,
  defaultRecipient,
}: {
  templates: string[];
  restrictedToSelf: boolean;
  defaultRecipient: string;
}) {
  const t = useTranslations("adminEmail.testSend");
  const queryClient = useQueryClient();
  const form = useForm<TestSendValues>({
    resolver: zodResolver(testSendSchema),
    defaultValues: {
      recipient_email: defaultRecipient,
      template_name: templates[0] ?? "",
      subject: t("defaultSubject"),
    },
  });
  const mutation = useMutation({
    mutationFn: (values: TestSendValues) =>
      sendTestEmail({
        ...values,
        event_type: TEST_EVENT_TYPE,
        context: {},
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminEmail.all,
      });
    },
  });
  const restricted =
    mutation.isError &&
    apiErrorCode(mutation.error) === "test_send_recipient_restricted";
  const { errors } = form.formState;

  return (
    <section className={CARD_CLASS} aria-labelledby="email-test-send-title">
      <h2 id="email-test-send-title" className={CARD_TITLE_CLASS}>
        {t("title")}
      </h2>
      {restrictedToSelf ? (
        <p className="mb-3 text-sm text-[#68647b]">{t("restrictedNotice")}</p>
      ) : null}
      <form
        noValidate
        aria-label={t("title")}
        className="space-y-3"
        onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className={LABEL_CLASS}>
            {t("recipient")}
            <input
              type="email"
              className={INPUT_CLASS}
              readOnly={restrictedToSelf}
              {...form.register("recipient_email")}
            />
            {errors.recipient_email ? (
              <span className="text-xs text-red-700">{t("invalidEmail")}</span>
            ) : null}
          </label>
          <label className={LABEL_CLASS}>
            {t("template")}
            <select className={INPUT_CLASS} {...form.register("template_name")}>
              {templates.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label className={LABEL_CLASS}>
            {t("subject")}
            <input className={INPUT_CLASS} {...form.register("subject")} />
          </label>
        </div>
        <p className={HELP_TEXT_CLASS}>{t("help")}</p>
        <button
          type="submit"
          className={PRIMARY_BUTTON_CLASS}
          disabled={mutation.isPending || templates.length === 0}
        >
          {mutation.isPending ? t("sending") : t("send")}
        </button>
      </form>
      {mutation.isSuccess ? (
        <p
          role="status"
          className={`mt-3 text-sm ${
            mutation.data.sent ? "text-emerald-700" : "text-red-700"
          }`}
        >
          {mutation.data.sent
            ? t("sent", { provider: mutation.data.provider })
            : t("notSent", { provider: mutation.data.provider })}
        </p>
      ) : null}
      {restricted ? (
        <p role="alert" className="mt-3 text-sm text-red-700">
          {t("restrictedError")}
        </p>
      ) : mutation.isError ? (
        <div className="mt-3">
          <AdminQueryError
            error={mutation.error}
            onRetry={() => mutation.reset()}
          />
        </div>
      ) : null}
    </section>
  );
}
