// Leaving the app for the payment provider's hosted pages (kept apart so tests can stub it).

export function redirectToProvider(url: string): void {
  window.location.assign(url);
}

export type CheckoutReturn = "success" | "cancel" | null;

/** `?checkout=success|cancel` set by the provider's return URLs. */
export function readCheckoutReturn(): CheckoutReturn {
  if (typeof window === "undefined") return null;
  const value = new URLSearchParams(window.location.search).get("checkout");
  return value === "success" || value === "cancel" ? value : null;
}
