import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ContactDemoFormCard } from "@/components/public/pages/contact/ContactDemoFormCard";
import {
  ContactSubmissionError,
  type ContactSubmissionConfig,
} from "@/lib/public-site/contact";

const submit = vi.hoisted(() => vi.fn());

vi.mock("@/lib/public-site/contact", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/public-site/contact")>();
  return {
    ...actual,
    submitContactForm: (values: unknown, config: unknown) =>
      submit(values, config),
  };
});

const CONFIG: ContactSubmissionConfig = {
  mode: "api",
  apiEndpoint: "https://api.example.com/contact",
  mailtoAddress: null,
  externalSubmitUrl: null,
  schedulerUrl: null,
  captchaProvider: null,
  captchaSiteKey: null,
};

function renderCard(
  props: Partial<Parameters<typeof ContactDemoFormCard>[0]> = {},
) {
  return render(
    <ContactDemoFormCard
      submissionConfig={CONFIG}
      supportHref="mailto:support@example.com"
      schedulerHref={null}
      {...props}
    />,
  );
}

const nameInput = () => screen.getByLabelText(/First name\s+Last name/);
const submitButton = () =>
  screen.getByRole("button", { name: "Submit Request" });

async function fillForm({ consent = true } = {}): Promise<void> {
  await userEvent.type(nameInput(), "Ada Lovelace");
  await userEvent.type(screen.getByLabelText("Work email"), "ada@example.com");
  await userEvent.type(screen.getByLabelText("Company name"), "Engines");
  await userEvent.selectOptions(screen.getByLabelText("Team size"), "11-50");
  await userEvent.selectOptions(
    screen.getByLabelText("Your role"),
    "Security / Compliance",
  );
  await userEvent.selectOptions(
    screen.getByLabelText("Primary use case"),
    "Governance and audit readiness",
  );
  await userEvent.type(
    screen.getByLabelText("Message"),
    "We need audit-ready answers.",
  );
  if (consent) {
    await userEvent.click(screen.getByRole("checkbox"));
  }
}

beforeEach(() => {
  submit.mockReset();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ContactDemoFormCard validation", () => {
  it("reports every missing field and does not submit", async () => {
    renderCard();
    await userEvent.click(submitButton());

    for (const message of [
      "Enter a valid full name.",
      "Enter a valid work email address.",
      "Enter a valid company name.",
      "Select a team size.",
      "Select your role or title.",
      "Select your primary use case.",
      "Enter a message of at least 10 characters.",
    ]) {
      expect(
        await screen.findByText(message, { selector: "p[role='alert']" }),
      ).toBeInTheDocument();
    }
    expect(submit).not.toHaveBeenCalled();
  });

  it("requires consent", async () => {
    renderCard();
    await fillForm({ consent: false });
    await userEvent.click(submitButton());

    expect(
      await screen.findByText(
        "Consent is required before submitting the request.",
      ),
    ).toBeInTheDocument();
    expect(submit).not.toHaveBeenCalled();
  });
});

describe("ContactDemoFormCard submission", () => {
  it("confirms an API submission and clears the form", async () => {
    submit.mockResolvedValue({
      channel: "api",
      redirectTo: null,
      successMessage: "ignored",
    });
    renderCard();
    await fillForm();
    await userEvent.click(submitButton());

    expect(
      await screen.findByText("Thanks. Your request was received."),
    ).toBeInTheDocument();
    expect(submit).toHaveBeenCalledWith(
      expect.objectContaining({
        fullName: "Ada Lovelace",
        workEmail: "ada@example.com",
        teamSize: "11-50",
        roleTitle: "Security / Compliance",
        useCase: "Governance and audit readiness",
        consentAccepted: true,
      }),
      CONFIG,
    );
    await waitFor(() => expect(nameInput()).toHaveValue(""));
    expect(screen.getByRole("checkbox")).not.toBeChecked();
  });

  it("follows the redirect returned by the submission channel", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    submit.mockResolvedValue({
      channel: "external",
      redirectTo: "https://calendar.example.com/demo",
      successMessage: "ignored",
    });
    renderCard();
    await fillForm();
    await userEvent.click(submitButton());

    expect(
      await screen.findByText(
        "Redirecting you to the configured scheduling flow.",
      ),
    ).toBeInTheDocument();
    expect(assign).toHaveBeenCalledWith("https://calendar.example.com/demo");
  });

  it("disables the button while submitting", async () => {
    submit.mockReturnValue(new Promise(() => undefined));
    renderCard();
    await fillForm();
    await userEvent.click(submitButton());

    expect(
      await screen.findByRole("button", { name: "Submitting..." }),
    ).toBeDisabled();
  });

  it("explains a classified failure and offers the scheduler", async () => {
    submit.mockRejectedValue(
      new ContactSubmissionError("rate_limited", "raw message"),
    );
    renderCard({ schedulerHref: "https://calendar.example.com/demo" });
    await fillForm();
    await userEvent.click(submitButton());

    expect(
      await screen.findByText(
        "Too many requests right now. Please wait a moment and retry.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("raw message")).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Retry with alternate contact path" }),
    ).toHaveAttribute("href", "https://calendar.example.com/demo");
    expect(
      screen.getByRole("link", { name: "Schedule via calendar" }),
    ).toBeInTheDocument();
    // values are kept so the visitor can try again
    expect(nameInput()).toHaveValue("Ada Lovelace");
  });

  it("hides internal error text and falls back to the support address", async () => {
    submit.mockRejectedValue(new Error("TypeError: internal detail"));
    renderCard();
    await fillForm();
    await userEvent.click(submitButton());

    expect(
      await screen.findByText(
        "Unable to submit your request right now. Please try again.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/internal detail/)).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Retry with alternate contact path" }),
    ).toHaveAttribute("href", "mailto:support@example.com");
    expect(
      screen.queryByRole("link", { name: "Schedule via calendar" }),
    ).not.toBeInTheDocument();
  });
});

describe("ContactDemoFormCard configuration", () => {
  it("disables submission when nothing is configured", () => {
    renderCard({
      submissionConfig: { ...CONFIG, mode: "unavailable", apiEndpoint: null },
    });

    expect(
      screen.getByText(/Contact submission is not configured right now/),
    ).toBeInTheDocument();
    expect(submitButton()).toBeDisabled();
  });

  it("shows a CAPTCHA field for the configured provider", () => {
    renderCard({
      submissionConfig: { ...CONFIG, captchaProvider: "turnstile" },
    });

    expect(
      screen.getByLabelText(/CAPTCHA token \(turnstile\)/),
    ).toBeInTheDocument();
  });
});
