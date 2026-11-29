export function validateBuildEnvironment(
  env: Record<string, string | undefined>,
): string[];
export const DEV_ONLY_FLAGS: readonly string[];
export const DEV_ONLY_SECRETS: readonly string[];
export function isSameOriginPath(value: string): boolean;
