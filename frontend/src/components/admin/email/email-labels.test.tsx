import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useEmailLabels } from "@/components/admin/email/email-labels";
import { renderWithProviders } from "@/test/render";
import openapi from "../../../../openapi.json";
import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";

const EVENTS = openapi.components.schemas.EmailEventType.enum;
const TEMPLATES = {
  "invite.html": "Invitations",
  "role_changed.html": "Role changed",
  "password_set_by_admin.html": "New password set by an administrator",
  "mfa_reset.html": "Two-step verification reset",
  "email_changed_old.html": "Email address changed (to the old address)",
  "service_token_created.html": "New service account token",
};

function Labels({ names }: { names: string[] }) {
  const { templateLabel } = useEmailLabels();
  return <p>{names.map(templateLabel).join("; ")}</p>;
}

describe("email labels", () => {
  it.each(Object.entries({ en, de, es, fr, ar, fa }))(
    "names every kind of email in %s",
    (_, messages) => {
      const labels: Record<string, string> =
        messages.notificationCenter.emailEvents;
      expect(EVENTS.filter((event) => !labels[event])).toEqual([]);
    },
  );

  it("names the templates", () => {
    renderWithProviders(<Labels names={Object.keys(TEMPLATES)} />);
    expect(
      screen.getByText(Object.values(TEMPLATES).join("; ")),
    ).toBeInTheDocument();
  });
});
