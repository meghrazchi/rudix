// Formatting for provider amounts (integers in the currency's minor unit).

const ZERO_DECIMAL = new Set([
  "bif",
  "clp",
  "djf",
  "gnf",
  "jpy",
  "kmf",
  "krw",
  "mga",
  "pyg",
  "rwf",
  "ugx",
  "vnd",
  "vuv",
  "xaf",
  "xof",
  "xpf",
]);

export function formatMinorAmount(
  amountMinor: number,
  currency: string,
  locale?: string,
): string {
  const code = currency.toLowerCase();
  const major = ZERO_DECIMAL.has(code) ? amountMinor : amountMinor / 100;
  try {
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency: code.toUpperCase(),
    }).format(major);
  } catch {
    return `${major.toFixed(2)} ${code.toUpperCase()}`;
  }
}
