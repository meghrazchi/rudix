"use client";

import Image from "next/image";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import {
  PUBLIC_FOCUS_RING_CLASS,
  PublicActionLink,
} from "@/components/public/PublicActionLink";
import { PublicSolutionsMenu } from "@/components/public/PublicSolutionsMenu";
import { usePathname } from "@/i18n/navigation";
import type { PublicSiteLinks } from "@/lib/public-site/links";

/** True when `pathname` is `href` or one of its sub-pages (e.g. /solutions/hr). */
export function isActiveNavHref(pathname: string, href: string): boolean {
  if (!href.startsWith("/") || href === "/") {
    return false;
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

type PublicHeaderProps = {
  links: PublicSiteLinks;
};

export function PublicHeader({ links }: PublicHeaderProps) {
  const t = useTranslations("public.nav");
  const a11y = useTranslations("public.a11y");
  const navItems = [
    { key: "product", label: t("items.product"), href: links.product },
    { key: "solutions", label: t("items.solutions"), href: links.solutions },
    { key: "security", label: t("items.security"), href: links.security },
    { key: "pricing", label: t("items.pricing"), href: links.pricing },
  ] as const;
  const pathname = usePathname();
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [isSolutionsMenuOpen, setIsSolutionsMenuOpen] = useState(false);
  const isBackdropVisible = isMobileMenuOpen || isSolutionsMenuOpen;
  const menuButtonRef = useRef<HTMLButtonElement | null>(null);
  const firstMobileLinkRef = useRef<HTMLAnchorElement | null>(null);
  const mobileMenuId = useId();

  useEffect(() => {
    if (!isMobileMenuOpen) {
      return;
    }

    firstMobileLinkRef.current?.focus();
  }, [isMobileMenuOpen]);

  useEffect(() => {
    if (!isMobileMenuOpen) {
      return;
    }

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") {
        return;
      }
      setIsMobileMenuOpen(false);
      requestAnimationFrame(() => {
        menuButtonRef.current?.focus();
      });
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [isMobileMenuOpen]);

  return (
    <>
      <header className="border-site-border bg-site-surface sticky top-0 z-30 border-b shadow-[0_2px_12px_-4px_rgba(15,17,23,0.08)]">
        <div className="mx-auto flex h-16 w-full max-w-7xl items-center justify-between px-4 lg:px-8">
          <div className="flex items-center gap-8">
            <PublicActionLink
              href={links.home}
              className="flex items-center gap-2 rounded-md"
              ariaLabel={a11y("homeLink")}
            >
              <Image
                src="/brand/rudix-mark.svg"
                alt={a11y("logoAlt")}
                width={24}
                height={24}
                className="h-6 w-6"
              />
              <span className="text-site-ink text-[15px] font-semibold tracking-tight">
                Rudix
              </span>
            </PublicActionLink>

            <nav
              aria-label={t("primaryNav")}
              className="hidden items-center gap-1 md:flex"
            >
              {navItems.map((item) => {
                const isActive = isActiveNavHref(pathname, item.href);
                if (item.key === "solutions") {
                  return (
                    <PublicSolutionsMenu
                      key={item.key}
                      href={item.href}
                      label={item.label}
                      isActive={isActive}
                      open={isSolutionsMenuOpen}
                      onOpenChange={setIsSolutionsMenuOpen}
                    />
                  );
                }
                return (
                  <PublicActionLink
                    key={item.key}
                    href={item.href}
                    ariaCurrent={isActive ? "page" : undefined}
                    className={`hover:bg-site-muted hover:text-site-ink rounded-full px-3 py-1.5 text-sm transition-colors ${
                      isActive
                        ? "bg-site-muted text-site-ink font-medium"
                        : "text-site-ink-muted"
                    }`}
                  >
                    {item.label}
                  </PublicActionLink>
                );
              })}
            </nav>
          </div>

          <div className="hidden items-center gap-3 md:flex">
            <PublicActionLink
              href={links.login}
              className="text-site-ink-muted hover:text-site-ink rounded-md px-1 text-sm transition-colors"
            >
              {t("login")}
            </PublicActionLink>
            <PublicActionLink
              href={links.requestDemo}
              className="bg-site-accent text-site-on-accent hover:bg-site-accent-hover inline-flex h-9 items-center rounded-full px-4 text-sm font-medium transition-colors"
            >
              {t("requestDemo")}
            </PublicActionLink>
          </div>

          <button
            ref={menuButtonRef}
            type="button"
            aria-expanded={isMobileMenuOpen}
            aria-controls={mobileMenuId}
            aria-label={isMobileMenuOpen ? t("closeMenu") : t("openMenu")}
            className={`border-site-border bg-site-surface text-site-ink rounded-full border p-2 md:hidden ${PUBLIC_FOCUS_RING_CLASS}`}
            onClick={() => {
              setIsMobileMenuOpen((previous) => !previous);
            }}
          >
            {isMobileMenuOpen ? (
              <svg aria-hidden="true" viewBox="0 0 24 24" className="h-4 w-4">
                <path
                  d="M6 6 18 18M18 6 6 18"
                  stroke="currentColor"
                  strokeWidth="1.8"
                />
              </svg>
            ) : (
              <svg aria-hidden="true" viewBox="0 0 24 24" className="h-4 w-4">
                <path
                  d="M4 7h16M4 12h16M4 17h16"
                  stroke="currentColor"
                  strokeWidth="1.8"
                />
              </svg>
            )}
          </button>
        </div>

        {isMobileMenuOpen ? (
          <div
            id={mobileMenuId}
            className="rudix-mobile-drawer block md:hidden"
          >
            <nav
              aria-label={t("mobileNav")}
              className="border-site-border bg-site-surface border-t px-4 py-4 shadow-[0_12px_28px_-12px_rgba(15,17,23,0.12)]"
            >
              <ul className="space-y-1">
                {navItems.map((item, index) => (
                  <li key={item.label}>
                    <PublicActionLink
                      href={item.href}
                      ariaCurrent={
                        isActiveNavHref(pathname, item.href)
                          ? "page"
                          : undefined
                      }
                      className={`text-site-ink hover:bg-site-muted block rounded-xl px-3 py-2.5 text-base font-medium ${
                        isActiveNavHref(pathname, item.href)
                          ? "bg-site-muted"
                          : ""
                      }`}
                      onClick={() => {
                        setIsMobileMenuOpen(false);
                      }}
                      ref={index === 0 ? firstMobileLinkRef : undefined}
                    >
                      {item.label}
                    </PublicActionLink>
                  </li>
                ))}
              </ul>

              <div className="border-site-border mt-4 flex flex-col gap-2 border-t pt-4">
                <PublicActionLink
                  href={links.login}
                  className="border-site-border text-site-ink hover:bg-site-muted rounded-full border px-4 py-2.5 text-center text-sm font-medium"
                  onClick={() => {
                    setIsMobileMenuOpen(false);
                  }}
                >
                  {t("login")}
                </PublicActionLink>
                <PublicActionLink
                  href={links.requestDemo}
                  className="bg-site-accent text-site-on-accent hover:bg-site-accent-hover rounded-full px-4 py-2.5 text-center text-sm font-medium"
                  onClick={() => {
                    setIsMobileMenuOpen(false);
                  }}
                >
                  {t("requestDemo")}
                </PublicActionLink>
              </div>
            </nav>
          </div>
        ) : null}
      </header>
      {isBackdropVisible ? (
        <div
          aria-hidden="true"
          data-testid="public-menu-backdrop"
          onClick={() => {
            setIsMobileMenuOpen(false);
            setIsSolutionsMenuOpen(false);
          }}
          className="rudix-backdrop-fade bg-site-ink/15 fixed inset-0 top-16 z-20 backdrop-blur-sm"
        />
      ) : null}
    </>
  );
}
