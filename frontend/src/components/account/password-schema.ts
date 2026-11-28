import { z } from "zod";

// Client-side checks mirror the server defaults (AUTH_PASSWORD_MIN_LENGTH=8);
// the server policy stays authoritative and answers violation codes.
export const PASSWORD_MIN_LENGTH = 8;
export const PASSWORD_MAX_LENGTH = 1024;

export function buildNewPasswordSchema(messages: {
  required: string;
  minLength: string;
  maxLength: string;
  mismatch: string;
}) {
  return z
    .object({
      password: z
        .string()
        .min(1, messages.required)
        .min(PASSWORD_MIN_LENGTH, messages.minLength)
        .max(PASSWORD_MAX_LENGTH, messages.maxLength),
      confirm: z.string(),
    })
    .refine((values) => values.password === values.confirm, {
      message: messages.mismatch,
      path: ["confirm"],
    });
}

export type NewPasswordValues = { password: string; confirm: string };
