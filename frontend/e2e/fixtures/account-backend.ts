import { randomBytes } from "node:crypto";

import type { Page, Route } from "@playwright/test";

import { mockCorsHeaders } from "../support/mock-cors";

// Stateful mocked backend for e2e/account-recovery.spec.ts (0.9.0, R09-01).
// It mirrors the real contracts: one 202 body for every recovery request,
// 400 invalid_or_expired_token for any unusable token, 403
// email_not_verified after a correct password, and a password reset that
// revokes every session (old access and refresh tokens answer 401). Mail
// goes to an in-memory outbox with fragment links, as the worker sends them.
//
// One deliberate difference: the real POST /team/invitations/accept sets
// email_verified_at (the invitation arrived by email), so a real invitee is
// never asked to verify. This mock keeps the address unverified after accept,
// as if AUTH_EMAIL_VERIFICATION_REQUIRED applied, so one flow can exercise
// the 403 email_not_verified login, the resend action and the verify page.
// The real-stack spec (e2e-integration/account-recovery.spec.ts) has no
// verify step for that reason.

export const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
export const INVITE_TOKEN = "e2e-invite-token-000000000000000000000000";

export type OutboxMessage = { to: string; subject: string; link: string };

type Account = {
  email: string;
  password: string | null;
  verified: boolean;
};

export class AccountBackend {
  readonly outbox: OutboxMessage[] = [];
  readonly log: Array<{ path: string; status: number }> = [];
  private account: Account;
  private tokens = new Map<string, "email_verification" | "password_reset">();
  private activeAccessTokens = new Set<string>();
  private refreshable = false;
  private counter = 0;
  lastAccessToken: string | null = null;

  constructor(
    private readonly frontendUrl: string,
    email: string,
  ) {
    this.account = { email, password: null, verified: false };
  }

  lastLink(): string {
    const message = this.outbox.at(-1);
    if (!message) throw new Error("outbox is empty");
    return message.link;
  }

  statusesFor(path: string): number[] {
    return this.log.filter((e) => e.path === path).map((e) => e.status);
  }

  private mint(purpose: "email_verification" | "password_reset"): string {
    this.counter += 1;
    const token = `${purpose}-${this.counter}-${randomBytes(8).toString("hex")}`;
    // A newer link revokes older links of the same purpose.
    for (const [key, value] of this.tokens) {
      if (value === purpose) this.tokens.delete(key);
    }
    this.tokens.set(token, purpose);
    return token;
  }

  private send(purpose: "email_verification" | "password_reset"): void {
    const token = this.mint(purpose);
    const path =
      purpose === "password_reset" ? "/en/reset-password" : "/en/verify-email";
    this.outbox.push({
      to: this.account.email,
      subject: purpose,
      link: `${this.frontendUrl}${path}#token=${token}`,
    });
  }

  private session(): Record<string, string | number> {
    this.counter += 1;
    const accessToken = `e2e-access-${this.counter}`;
    this.activeAccessTokens.add(accessToken);
    this.lastAccessToken = accessToken;
    this.refreshable = true;
    return {
      access_token: accessToken,
      token_type: "bearer",
      expires_in: 900,
      user_id: "e2e-invited-user",
      email: this.account.email,
      role: "member",
      organization_id: ORG_ID,
      organization_name: "Rudix E2E Org",
      session_id: `session-${this.counter}`,
    };
  }

  private consume(token: unknown, purpose: string): boolean {
    if (typeof token !== "string" || this.tokens.get(token) !== purpose) {
      return false;
    }
    this.tokens.delete(token);
    return true;
  }

  private bearer(route: Route): string | null {
    const header = route.request().headers()["authorization"] ?? "";
    return header.startsWith("Bearer ") ? header.slice(7) : null;
  }

  async install(page: Page): Promise<void> {
    await page.route("**/api/v1/**", (route) => this.handle(route));
  }

  private async reply(
    route: Route,
    path: string,
    status: number,
    body: unknown,
  ): Promise<void> {
    this.log.push({ path, status });
    await route.fulfill({
      status,
      headers: {
        "content-type": "application/json",
        "x-request-id": `req-${this.log.length}`,
        ...mockCorsHeaders(route.request()),
      },
      body: JSON.stringify(body),
    });
  }

  private error(code: string, message: string) {
    return {
      error: { code, message, request_id: "req-e2e", details: null },
      detail: { code, message },
    };
  }

  private async handle(route: Route): Promise<void> {
    const request = route.request();
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers: mockCorsHeaders(request) });
      return;
    }
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    const body = (request.postDataJSON() ?? {}) as Record<string, unknown>;
    const invalidToken = this.error(
      "invalid_or_expired_token",
      "This link is invalid or has expired.",
    );

    switch (`${request.method()} ${path}`) {
      case "POST /team/invitations/accept": {
        if (body.token !== INVITE_TOKEN) {
          await this.reply(route, path, 404, {
            detail: "Invitation not found or already used",
          });
          return;
        }
        this.account.password = String(body.password);
        await this.reply(route, path, 200, {
          accepted: true,
          email: this.account.email,
          role: "member",
          organization_name: "Rudix E2E Org",
          existing_account: false,
          password_set: true,
        });
        return;
      }
      case "POST /auth/login": {
        if (
          body.email !== this.account.email ||
          body.password !== this.account.password
        ) {
          await this.reply(route, path, 401, {
            detail: "Invalid email or password",
          });
          return;
        }
        if (!this.account.verified) {
          await this.reply(
            route,
            path,
            403,
            this.error(
              "email_not_verified",
              "Confirm your email address before signing in.",
            ),
          );
          return;
        }
        await this.reply(route, path, 200, this.session());
        return;
      }
      case "POST /auth/resend-verification":
      case "POST /auth/forgot-password": {
        if (body.email === this.account.email) {
          this.send(
            path === "/auth/forgot-password"
              ? "password_reset"
              : "email_verification",
          );
        }
        await this.reply(route, path, 202, { accepted: true });
        return;
      }
      case "POST /auth/verify-email": {
        if (!this.consume(body.token, "email_verification")) {
          await this.reply(route, path, 400, invalidToken);
          return;
        }
        this.account.verified = true;
        await this.reply(route, path, 200, { verified: true });
        return;
      }
      case "POST /auth/reset-password": {
        if (!this.consume(body.token, "password_reset")) {
          await this.reply(route, path, 400, invalidToken);
          return;
        }
        this.account.password = String(body.new_password);
        this.activeAccessTokens.clear();
        this.refreshable = false;
        await this.reply(route, path, 200, { reset: true });
        return;
      }
      case "POST /auth/token/refresh": {
        if (!this.refreshable) {
          await this.reply(
            route,
            path,
            401,
            this.error("session_invalid", "Refresh session is not valid"),
          );
          return;
        }
        await this.reply(route, path, 200, this.session());
        return;
      }
      default:
        break;
    }

    const token = this.bearer(route);
    if (!token || !this.activeAccessTokens.has(token)) {
      await this.reply(route, path, 401, {
        detail: "Session has been revoked",
      });
      return;
    }
    if (path === "/auth/effective-permissions") {
      await this.reply(route, path, 200, {
        permissions: ["documents:view", "chat:use"],
        role: "member",
        custom_role_id: null,
      });
      return;
    }
    if (path === "/notifications/unread-count") {
      await this.reply(route, path, 200, { unread_count: 0 });
      return;
    }
    await this.reply(route, path, 404, { detail: "No e2e mock" });
  }
}
