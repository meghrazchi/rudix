import { useId } from "react";
import type { CSSProperties, ReactNode } from "react";

import { SiteIcon } from "@/components/public/site/primitives";

export type PatternVariant =
  | "dots"
  | "hatch"
  | "grid"
  | "concentric"
  | "diagonal"
  | "rings"
  | "diamonds"
  | "crosshair"
  | "blueprint"
  | "modern";

const CORNER_MASK_STYLE: CSSProperties = {
  WebkitMaskImage:
    "radial-gradient(circle at top right, black, transparent 70%)",
  maskImage: "radial-gradient(circle at top right, black, transparent 70%)",
};

const CENTER_MASK_STYLE: CSSProperties = {
  WebkitMaskImage:
    "radial-gradient(ellipse 78% 68% at 50% 45%, black 25%, transparent 82%)",
  maskImage:
    "radial-gradient(ellipse 78% 68% at 50% 45%, black 25%, transparent 82%)",
};

const CSS_PATTERNS: Partial<Record<PatternVariant, CSSProperties>> = {
  dots: {
    backgroundImage:
      "radial-gradient(rgba(67, 56, 202, 0.12) 1.5px, transparent 1.5px)",
    backgroundSize: "16px 16px",
  },
  hatch: {
    backgroundImage:
      "repeating-linear-gradient(45deg, rgba(67, 56, 202, 0.1) 0, rgba(67, 56, 202, 0.1) 1px, transparent 1px, transparent 12px), repeating-linear-gradient(-45deg, rgba(67, 56, 202, 0.1) 0, rgba(67, 56, 202, 0.1) 1px, transparent 1px, transparent 12px)",
  },
  grid: {
    backgroundImage:
      "linear-gradient(to right, rgba(67, 56, 202, 0.1) 1px, transparent 1px), linear-gradient(to bottom, rgba(67, 56, 202, 0.1) 1px, transparent 1px)",
    backgroundSize: "16px 16px",
  },
  concentric: {
    backgroundImage:
      "repeating-radial-gradient(circle at top right, rgba(67, 56, 202, 0.1) 0, rgba(67, 56, 202, 0.1) 1px, transparent 1px, transparent 14px)",
  },
  blueprint: {
    backgroundImage:
      "radial-gradient(rgba(67, 56, 202, 0.24) 1.25px, transparent 1.25px), linear-gradient(to right, rgba(67, 56, 202, 0.08) 1px, transparent 1px), linear-gradient(to bottom, rgba(67, 56, 202, 0.08) 1px, transparent 1px)",
    backgroundSize: "32px 32px",
    backgroundPosition: "-1px -1px, 0 0, 0 0",
  },
};

export function CardPatternBackground({
  pattern,
  uid,
  mask = "corner",
  className = "",
}: {
  pattern: PatternVariant;
  uid?: string;
  mask?: "corner" | "center";
  className?: string;
}) {
  const autoId = useId();
  const resolvedUid = uid ?? autoId;
  const maskStyle = mask === "center" ? CENTER_MASK_STYLE : CORNER_MASK_STYLE;
  const cssStyle = CSS_PATTERNS[pattern];
  if (cssStyle) {
    return (
      <div
        aria-hidden="true"
        className={`pointer-events-none absolute inset-0 z-0 ${className}`}
        style={{ ...maskStyle, ...cssStyle }}
      />
    );
  }

  if (pattern === "modern") {
    return (
      <div
        aria-hidden="true"
        className={`pointer-events-none absolute inset-0 z-0 overflow-hidden ${className}`}
      >
        {/* Layered ambient mesh glows */}
        <div className="bg-site-accent/12 absolute -top-32 -left-24 h-[460px] w-[560px] rounded-full blur-3xl" />
        <div className="bg-site-accent-soft absolute top-1/3 -right-24 h-[420px] w-[520px] rounded-full blur-3xl" />
        <div className="bg-site-success-soft/80 absolute -bottom-32 left-1/3 h-[340px] w-[480px] rounded-full blur-3xl" />

        {/* Flowing modern silk-wave topographic contours */}
        <svg
          className="absolute inset-0 h-full w-full"
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 1440 900"
          preserveAspectRatio="xMidYMid slice"
          style={maskStyle}
        >
          <defs>
            <linearGradient
              id={`${resolvedUid}-wave-a`}
              x1="0%"
              y1="0%"
              x2="100%"
              y2="100%"
            >
              <stop offset="0%" stopColor="#4338ca" stopOpacity="0.04" />
              <stop offset="50%" stopColor="#4338ca" stopOpacity="0.22" />
              <stop offset="100%" stopColor="#6366f1" stopOpacity="0.04" />
            </linearGradient>
            <linearGradient
              id={`${resolvedUid}-wave-b`}
              x1="100%"
              y1="0%"
              x2="0%"
              y2="100%"
            >
              <stop offset="0%" stopColor="#6366f1" stopOpacity="0.03" />
              <stop offset="50%" stopColor="#4338ca" stopOpacity="0.16" />
              <stop offset="100%" stopColor="#047857" stopOpacity="0.06" />
            </linearGradient>
          </defs>

          <g
            fill="none"
            stroke={`url(#${resolvedUid}-wave-a)`}
            strokeWidth="1.25"
          >
            <path d="M-80 180 C 260 60, 520 340, 880 220 C 1140 135, 1300 260, 1520 180" />
            <path d="M-80 235 C 280 115, 540 390, 900 270 C 1160 185, 1320 310, 1520 230" />
            <path d="M-80 290 C 300 170, 560 440, 920 320 C 1180 235, 1340 360, 1520 280" />
            <path d="M-80 345 C 320 225, 580 490, 940 370 C 1200 285, 1360 410, 1520 330" />
            <path d="M-80 400 C 340 280, 600 540, 960 420 C 1220 335, 1380 460, 1520 380" />
          </g>

          <g
            fill="none"
            stroke={`url(#${resolvedUid}-wave-b)`}
            strokeWidth="1.25"
          >
            <path d="M-80 560 C 240 680, 560 420, 920 550 C 1180 645, 1340 500, 1520 590" />
            <path d="M-80 615 C 260 735, 580 475, 940 605 C 1200 700, 1360 555, 1520 645" />
            <path d="M-80 670 C 280 790, 600 530, 960 660 C 1220 755, 1380 610, 1520 700" />
            <path d="M-80 725 C 300 845, 620 585, 980 715 C 1240 810, 1400 665, 1520 755" />
            <path d="M-80 780 C 320 900, 640 640, 1000 770 C 1260 865, 1420 720, 1520 810" />
          </g>
        </svg>
      </div>
    );
  }

  if (pattern === "rings") {
    return (
      <div
        aria-hidden="true"
        className={`pointer-events-none absolute inset-0 z-0 ${className}`}
        style={maskStyle}
      >
        <svg
          className="h-full w-full"
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 240 240"
          preserveAspectRatio="xMaxYMin slice"
        >
          <g
            fill="none"
            stroke="#4338ca"
            strokeOpacity="0.12"
            strokeWidth="1.25"
          >
            <circle cx="240" cy="0" r="28" />
            <circle cx="240" cy="0" r="52" />
            <circle cx="240" cy="0" r="76" />
            <circle cx="240" cy="0" r="100" />
            <circle cx="240" cy="0" r="124" />
            <circle cx="240" cy="0" r="148" />
          </g>
        </svg>
      </div>
    );
  }

  const patternId = `${resolvedUid}-${pattern}`;

  return (
    <div
      aria-hidden="true"
      className={`pointer-events-none absolute inset-0 z-0 ${className}`}
      style={maskStyle}
    >
      <svg className="h-full w-full" xmlns="http://www.w3.org/2000/svg">
        <defs>
          {pattern === "diagonal" ? (
            <pattern
              id={patternId}
              width="12"
              height="12"
              patternUnits="userSpaceOnUse"
              patternTransform="rotate(45)"
            >
              <line
                x1="0"
                y1="0"
                x2="0"
                y2="12"
                stroke="#4338ca"
                strokeOpacity="0.12"
                strokeWidth="1.25"
              />
            </pattern>
          ) : pattern === "diamonds" ? (
            <pattern
              id={patternId}
              width="24"
              height="24"
              patternUnits="userSpaceOnUse"
            >
              <path
                d="M 12 0 L 24 12 L 12 24 L 0 12 Z"
                fill="none"
                stroke="#4338ca"
                strokeOpacity="0.11"
                strokeWidth="1"
              />
            </pattern>
          ) : (
            <pattern
              id={patternId}
              width="24"
              height="24"
              patternUnits="userSpaceOnUse"
            >
              <path
                d="M6 3v6M3 6h6M18 15v6M15 18h6"
                stroke="#4338ca"
                strokeOpacity="0.14"
                strokeWidth="1.25"
                strokeLinecap="round"
              />
            </pattern>
          )}
        </defs>
        <rect width="100%" height="100%" fill={`url(#${patternId})`} />
      </svg>
    </div>
  );
}

type PatternCardProps = {
  icon?: string;
  badge?: string;
  pattern: PatternVariant;
  eyebrow?: string;
  title: string;
  description: string;
  footer?: ReactNode;
  className?: string;
};

/**
 * Shared public-site card with a masked top-right geometric pattern, solid
 * accent icon tile (or numbered badge), and primary border hover state.
 * Renders as <li>.
 */
export function PatternCard({
  icon,
  badge,
  pattern,
  eyebrow,
  title,
  description,
  footer,
  className = "",
}: PatternCardProps) {
  const uid = useId();

  return (
    <li
      className={`border-site-border bg-site-surface hover:border-site-accent relative flex flex-col justify-between overflow-hidden rounded-xl border p-6 transition-colors ${className}`}
    >
      <CardPatternBackground pattern={pattern} uid={uid} />
      <div className="relative z-10">
        {icon ? (
          <span className="bg-site-accent text-site-on-accent mb-5 flex h-11 w-11 items-center justify-center rounded-xl">
            <SiteIcon name={icon} className="text-xl" />
          </span>
        ) : badge ? (
          <span className="bg-site-accent-soft text-site-accent-ink mb-5 inline-flex rounded-full px-2.5 py-1 font-mono text-xs font-semibold">
            {badge}
          </span>
        ) : null}
        {eyebrow ? (
          <p className="text-site-accent mb-2 text-[11px] font-semibold tracking-widest uppercase">
            {eyebrow}
          </p>
        ) : null}
        <h3 className="text-site-ink mb-2 text-base font-semibold">{title}</h3>
        <p
          className={`text-site-ink-muted text-sm leading-6 ${
            footer ? "mb-5" : ""
          }`}
        >
          {description}
        </p>
      </div>
      {footer ? <div className="relative z-10">{footer}</div> : null}
    </li>
  );
}
