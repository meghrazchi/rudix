"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  SiteIcon,
  TEXT_LINK_ARROW_CLASS,
  TEXT_LINK_CLASS,
} from "@/components/public/site/primitives";

const MENU_GROUPS = [
  {
    key: "knowledgeOps",
    items: [
      {
        key: "knowledge",
        icon: "menu_book",
        href: "/solutions/internal-knowledge",
      },
      { key: "hr", icon: "badge", href: "/solutions/hr" },
      {
        key: "operations",
        icon: "settings_suggest",
        href: "/solutions/operations",
      },
      { key: "research", icon: "science", href: "/solutions/research" },
    ],
  },
  {
    key: "legalCompliance",
    items: [
      { key: "legal", icon: "gavel", href: "/solutions/legal" },
      { key: "compliance", icon: "policy", href: "/solutions/compliance" },
      {
        key: "procurement",
        icon: "inventory_2",
        href: "/solutions/procurement",
      },
      { key: "riskAudit", icon: "fact_check", href: "/solutions/risk-audit" },
    ],
  },
  {
    key: "customerRevenue",
    items: [
      { key: "sales", icon: "trending_up", href: "/solutions/sales" },
      { key: "support", icon: "support_agent", href: "/solutions/support" },
      { key: "portal", icon: "handshake", href: "/solutions/client-portal" },
      {
        key: "customerSuccess",
        icon: "groups",
        href: "/solutions/customer-success",
      },
    ],
  },
] as const;

type PublicSolutionsMenuProps = {
  href: string;
  label: string;
  isActive: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
};

/**
 * Lightweight desktop Solutions dropdown for PublicHeader. Clicking the trigger
 * navigates to /solutions while hovering or focusing reveals all departmental
 * solution pages grouped by category.
 */
export function PublicSolutionsMenu({
  href,
  label,
  isActive,
  open: controlledOpen,
  onOpenChange,
}: PublicSolutionsMenuProps) {
  const tCards = useTranslations("public.solutions.cards");
  const tFooter = useTranslations("public.footer.links");
  const [internalOpen, setInternalOpen] = useState(false);
  const open = controlledOpen ?? internalOpen;
  const setOpen = (next: boolean) => {
    setInternalOpen(next);
    onOpenChange?.(next);
  };
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setInternalOpen(false);
        onOpenChange?.(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  return (
    <div
      ref={containerRef}
      className="relative"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)}
      onBlur={(event) => {
        if (!containerRef.current?.contains(event.relatedTarget as Node)) {
          setOpen(false);
        }
      }}
    >
      <PublicActionLink
        href={href}
        ariaCurrent={isActive ? "page" : undefined}
        onClick={() => setOpen(false)}
        className={`hover:bg-site-muted hover:text-site-ink inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-sm transition-colors ${
          isActive
            ? "bg-site-muted text-site-ink font-medium"
            : "text-site-ink-muted"
        }`}
      >
        <span>{label}</span>
        <SiteIcon
          name="expand_more"
          className={`text-base transition-transform duration-200 ${
            open ? "rotate-180" : ""
          }`}
        />
      </PublicActionLink>

      {open ? (
        <div className="absolute start-0 top-full z-40 pt-2">
          <div className="rudix-menu-panel border-site-border bg-site-surface w-[700px] max-w-[92vw] rounded-2xl border p-5 shadow-[0_24px_60px_-24px_rgba(15,17,23,0.18)]">
            <div className="grid grid-cols-3 gap-5">
              {MENU_GROUPS.map((group, groupIndex) => (
                <div
                  key={group.key}
                  className="rudix-menu-col"
                  style={{ animationDelay: `${groupIndex * 45}ms` }}
                >
                  <p className="text-site-accent mb-2.5 flex items-center gap-1.5 text-[11px] font-semibold tracking-wider uppercase">
                    <span
                      aria-hidden="true"
                      className="bg-site-accent h-1.5 w-1.5 rounded-full"
                    />
                    {tCards(`groups.${group.key}`)}
                  </p>
                  <ul className="space-y-1">
                    {group.items.map((item) => (
                      <li key={item.key}>
                        <PublicActionLink
                          href={item.href}
                          onClick={() => setOpen(false)}
                          className="group hover:bg-site-canvas flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm transition-colors"
                        >
                          <SiteIcon
                            name={item.icon}
                            className="text-site-accent shrink-0 text-[18px]"
                          />
                          <span className="text-site-ink group-hover:text-site-accent font-medium whitespace-nowrap transition-colors">
                            {tCards(`items.${item.key}.title`)}
                          </span>
                        </PublicActionLink>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>

            <div className="border-site-border mt-4 flex items-center justify-end border-t pt-3.5">
              <PublicActionLink
                href={href}
                onClick={() => setOpen(false)}
                className={TEXT_LINK_CLASS}
              >
                <span>{tFooter("allSolutions")}</span>
                <SiteIcon
                  name="arrow_forward"
                  className={TEXT_LINK_ARROW_CLASS}
                />
              </PublicActionLink>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
