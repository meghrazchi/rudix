import {
  DEFAULT_LOCALE,
  LOCALE_COOKIE_NAME,
  isValidLocale,
  type SupportedLocale,
} from "@/i18n/routing";

/**
 * Strings for `app/global-error.tsx`. That boundary replaces the root layout,
 * so no NextIntlClientProvider exists and the message catalogues are not
 * loaded: these few strings are bundled directly instead.
 */
export type GlobalErrorMessages = {
  title: string;
  description: string;
  retry: string;
  home: string;
  reference: string;
};

export const GLOBAL_ERROR_MESSAGES: Record<
  SupportedLocale,
  GlobalErrorMessages
> = {
  en: {
    title: "This page could not be shown",
    description: "Something went wrong on our side. Try again, or go back.",
    retry: "Retry",
    home: "Back to homepage",
    reference: "Error reference",
  },
  de: {
    title: "Diese Seite konnte nicht angezeigt werden",
    description:
      "Bei uns ist etwas schiefgelaufen. Versuchen Sie es erneut oder gehen Sie zurück.",
    retry: "Erneut versuchen",
    home: "Zur Startseite",
    reference: "Fehlerreferenz",
  },
  es: {
    title: "No se pudo mostrar esta página",
    description:
      "Algo salió mal por nuestra parte. Inténtalo de nuevo o vuelve atrás.",
    retry: "Reintentar",
    home: "Volver al inicio",
    reference: "Referencia del error",
  },
  fr: {
    title: "Cette page n’a pas pu s’afficher",
    description:
      "Un problème est survenu de notre côté. Réessayez ou revenez en arrière.",
    retry: "Réessayer",
    home: "Retour à l’accueil",
    reference: "Référence de l’erreur",
  },
  ar: {
    title: "تعذّر عرض هذه الصفحة",
    description: "حدث خطأ من جانبنا. حاول مرة أخرى أو ارجع.",
    retry: "إعادة المحاولة",
    home: "العودة إلى الصفحة الرئيسية",
    reference: "مرجع الخطأ",
  },
  fa: {
    title: "این صفحه نمایش داده نشد",
    description: "مشکلی از سمت ما پیش آمد. دوباره تلاش کنید یا برگردید.",
    retry: "تلاش دوباره",
    home: "بازگشت به صفحه اصلی",
    reference: "شناسه خطا",
  },
};

function cookieLocale(cookieString: string): string | undefined {
  for (const part of cookieString.split(";")) {
    const [name, ...rest] = part.trim().split("=");
    if (name === LOCALE_COOKIE_NAME) return decodeURIComponent(rest.join("="));
  }
  return undefined;
}

/**
 * Locale for the global error boundary: the `<html lang>` of the page that
 * failed, else the NEXT_LOCALE cookie, else English.
 */
export function resolveGlobalErrorLocale(
  htmlLang: string | null | undefined,
  cookieString: string | null | undefined,
): SupportedLocale {
  const fromHtml = (htmlLang ?? "").trim().toLowerCase().split("-")[0];
  if (isValidLocale(fromHtml)) return fromHtml;
  const fromCookie = cookieLocale(cookieString ?? "");
  if (isValidLocale(fromCookie)) return fromCookie;
  return DEFAULT_LOCALE;
}
