import { randomBytes } from "node:crypto";

import type { Page, Route } from "@playwright/test";

import { mockCorsHeaders } from "../support/mock-cors";

// Stateful mocked backend for e2e/mfa.spec.ts (0.9.0, R09-02). It mirrors the
// real contracts: an organisation with mfa_required blocks a member without
// a factor at login (challenge with enrolment_required), enrolment ends with
// a session and recovery codes shown once, a later login asks for a second
// factor, and each recovery code works once (400 invalid_mfa_code after).
// TOTP codes are not computed here: the mock accepts VALID_TOTP_CODE.

export const ORG_ID = "5f0f7a1e-2d1c-4c55-9a43-3e7f6ad0b0aa";
export const VALID_TOTP_CODE = "246810";
const SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";

export class MfaBackend {
  readonly log: Array<{ path: string; status: number }> = [];
  private enrolled = false;
  private recoveryCodes = new Map<string, boolean>();
  private challenges = new Map<string, "challenge" | "enrolment">();
  private activeAccessTokens = new Set<string>();
  private refreshable = false;
  private counter = 0;

  constructor(
    readonly email: string,
    private readonly password: string,
  ) {}

  statusesFor(path: string): number[] {
    return this.log.filter((e) => e.path === path).map((e) => e.status);
  }

  /** Server-side sign-out: the refresh session is revoked. */
  signOut(): void {
    this.refreshable = false;
    this.activeAccessTokens.clear();
  }

  async install(page: Page): Promise<void> {
    await page.route("**/api/v1/**", (route) => this.handle(route));
  }

  private next(prefix: string): string {
    this.counter += 1;
    return `${prefix}-${this.counter}-${randomBytes(8).toString("hex")}`;
  }

  private session(): Record<string, unknown> {
    const accessToken = this.next("e2e-mfa-access");
    this.activeAccessTokens.add(accessToken);
    this.refreshable = true;
    return {
      access_token: accessToken,
      token_type: "bearer",
      expires_in: 900,
      user_id: "e2e-mfa-member",
      email: this.email,
      role: "member",
      organization_id: ORG_ID,
      organization_name: "MFA Required Org",
      session_id: this.next("session"),
      mfa_required: false,
    };
  }

  private error(code: string, message: string) {
    return {
      error: { code, message, request_id: "req-e2e", details: { code } },
      detail: { code, message },
    };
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

  private challengeOf(body: Record<string, unknown>) {
    const token = body.challenge_token;
    return typeof token === "string" ? this.challenges.get(token) : undefined;
  }

  private async handle(route: Route): Promise<void> {
    const request = route.request();
    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers: mockCorsHeaders(request) });
      return;
    }
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    const body = (request.postDataJSON() ?? {}) as Record<string, unknown>;
    const expired = this.error(
      "invalid_or_expired_token",
      "This sign-in step expired. Sign in again.",
    );

    switch (`${request.method()} ${path}`) {
      case "POST /auth/login": {
        if (body.email !== this.email || body.password !== this.password) {
          await this.reply(route, path, 401, {
            detail: "Invalid email or password",
          });
          return;
        }
        const token = this.next("challenge");
        this.challenges.set(token, this.enrolled ? "challenge" : "enrolment");
        await this.reply(route, path, 200, {
          mfa_required: true,
          challenge_token: token,
          methods: this.enrolled ? ["totp", "recovery_code"] : ["totp"],
          expires_in: 300,
          enrolment_required: !this.enrolled,
        });
        return;
      }
      case "POST /auth/mfa/enrolment/start": {
        if (this.challengeOf(body) !== "enrolment") {
          await this.reply(route, path, 400, expired);
          return;
        }
        await this.reply(route, path, 200, {
          secret: SECRET,
          otpauth_uri: `otpauth://totp/Rudix:${encodeURIComponent(this.email)}?secret=${SECRET}&issuer=Rudix`,
          expires_in: 600,
        });
        return;
      }
      case "POST /auth/mfa/enrolment/confirm": {
        if (this.challengeOf(body) !== "enrolment") {
          await this.reply(route, path, 400, expired);
          return;
        }
        if (body.code !== VALID_TOTP_CODE) {
          await this.reply(
            route,
            path,
            400,
            this.error("invalid_mfa_code", "The code is not valid."),
          );
          return;
        }
        this.challenges.delete(String(body.challenge_token));
        this.enrolled = true;
        const codes = Array.from({ length: 10 }, (_, index) =>
          `rcv${index}a-b${index}c2d`.slice(0, 11),
        );
        this.recoveryCodes = new Map(codes.map((code) => [code, false]));
        await this.reply(route, path, 200, {
          ...this.session(),
          recovery_codes: codes,
        });
        return;
      }
      case "POST /auth/mfa/verify": {
        if (this.challengeOf(body) !== "challenge") {
          await this.reply(route, path, 400, expired);
          return;
        }
        const recovery =
          typeof body.recovery_code === "string"
            ? body.recovery_code.trim().toLowerCase()
            : null;
        const ok =
          recovery !== null
            ? this.recoveryCodes.get(recovery) === false
            : body.code === VALID_TOTP_CODE;
        if (!ok) {
          await this.reply(
            route,
            path,
            400,
            this.error("invalid_mfa_code", "The code is not valid."),
          );
          return;
        }
        if (recovery !== null) this.recoveryCodes.set(recovery, true);
        this.challenges.delete(String(body.challenge_token));
        await this.reply(route, path, 200, this.session());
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
      case "POST /auth/logout": {
        this.signOut();
        await this.reply(route, path, 200, { success: true });
        return;
      }
      default:
        break;
    }

    const header = request.headers()["authorization"] ?? "";
    const token = header.startsWith("Bearer ") ? header.slice(7) : null;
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
    if (path === "/auth/mfa/status") {
      await this.reply(route, path, 200, {
        enabled: true,
        enrolled: this.enrolled,
        pending_enrolment: false,
        factor_type: this.enrolled ? "totp" : null,
        confirmed_at: null,
        last_used_at: null,
        recovery_codes_remaining: [...this.recoveryCodes.values()].filter(
          (used) => !used,
        ).length,
        organization_mfa_required: true,
        enrolment_due_at: null,
        step_up_mode: "mfa_enrolled",
        step_up_required: this.enrolled,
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
