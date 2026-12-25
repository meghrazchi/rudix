"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";

import { ServiceStatusBanner } from "@/components/admin/ServiceStatusBanner";
import { HelpCenterDrawer } from "@/components/help/HelpCenterDrawer";
import { KeyboardShortcutsModal } from "@/components/help/KeyboardShortcutsModal";
import { SkipLink } from "@/components/layout/SkipLink";
import { CommandPalette } from "@/components/layout/shell/CommandPalette";
import { SectionTabs } from "@/components/layout/shell/SectionTabs";
import {
  DesktopSidebar,
  MobileSidebar,
} from "@/components/layout/shell/Sidebar";
import { TopBar } from "@/components/layout/shell/TopBar";
import { useNavigation } from "@/components/layout/shell/use-navigation";
import { useShellShortcuts } from "@/components/layout/shell/use-shell-shortcuts";
import { useTopBarMenus } from "@/components/layout/shell/use-top-bar-menus";
import { OnboardingChecklist } from "@/components/onboarding/OnboardingChecklist";
import { PageHeadingContext } from "@/components/ui/page-heading";
import { trackPageView } from "@/lib/analytics";
import { clearAuthSensitiveQueryState } from "@/lib/api/query";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { HelpCenterContext, type HelpTopic } from "@/lib/help-center-context";
import { analyticsAreaOf } from "@/lib/navigation/analytics-area";
import {
  createDefaultOnboardingState,
  readOnboardingState,
  type OnboardingState,
} from "@/lib/onboarding";
import { RealtimeProvider } from "@/lib/realtime/RealtimeProvider";

const COLLAPSED_KEY = "sidebar_collapsed";

type AppShellProps = {
  session: AuthenticatedSession;
  /** Effective permissions; the role's own set is used while they load. */
  permissions?: ReadonlySet<string> | null;
  onSignOut: () => void;
  children: ReactNode;
};

/** Frame of every signed-in page. Its parts live in `layout/shell`. */
export function AppShell({
  session,
  permissions,
  onSignOut,
  children,
}: AppShellProps) {
  const t = useTranslations("appShell");
  const pathname = usePathname();
  const navigation = useNavigation(session, permissions);
  const { active } = navigation;
  const pageName = active ? navigation.label(active.key) : "Rudix";
  const menus = useTopBarMenus();
  const { close: closeMenus } = menus;

  const [pageOwnsHeading, setPageOwnsHeading] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [helpTopic, setHelpTopic] = useState<HelpTopic | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(
    () =>
      typeof window !== "undefined" &&
      localStorage.getItem(COLLAPSED_KEY) === "true",
  );
  const [onboarding, setOnboarding] = useState<OnboardingState>(
    createDefaultOnboardingState,
  );
  // Offered in the sidebar; the panel itself never opens over the page.
  const [checklistOffered, setChecklistOffered] = useState(false);
  const [checklistOpen, setChecklistOpen] = useState(false);

  useEffect(() => {
    const stored = readOnboardingState(session.userId);
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOnboarding(stored);
    setChecklistOffered(!stored.dismissed);
  }, [session.userId]);

  // Nothing of one organization may stay visible in another.
  const previousOrganizationId = useRef(session.organizationId);
  useEffect(() => {
    if (previousOrganizationId.current === session.organizationId) return;
    previousOrganizationId.current = session.organizationId;
    void clearAuthSensitiveQueryState();
  }, [session.organizationId]);

  // Announce route changes to screen readers.
  useEffect(() => {
    const announcer = document.getElementById("a11y-announcer");
    if (!announcer) return;
    announcer.textContent = "";
    const frame = requestAnimationFrame(() => {
      announcer.textContent = t("navigatedTo", { page: pageName });
    });
    return () => cancelAnimationFrame(frame);
  }, [pageName, t]);

  useEffect(() => {
    if (!active) return;
    void trackPageView({
      pageKey: active.key,
      route: pathname,
      surface: "app",
      featureArea: analyticsAreaOf(active),
    });
  }, [active, pathname]);

  const openSearch = useCallback(() => {
    closeMenus();
    setSearchOpen(true);
  }, [closeMenus]);
  const openKeyboardShortcuts = useCallback(() => {
    closeMenus();
    setHelpOpen(false);
    setShortcutsOpen(true);
  }, [closeMenus]);
  const openHelpCenter = useCallback(
    (topic?: HelpTopic) => {
      closeMenus();
      setHelpTopic(topic ?? null);
      setHelpOpen(true);
    },
    [closeMenus],
  );
  useShellShortcuts({
    onSearch: openSearch,
    onShortcuts: openKeyboardShortcuts,
  });
  const helpContext = useMemo(
    () => ({ openHelpCenter, openKeyboardShortcuts }),
    [openHelpCenter, openKeyboardShortcuts],
  );

  function toggleCollapsed() {
    localStorage.setItem(COLLAPSED_KEY, String(!collapsed));
    setCollapsed(!collapsed);
  }

  const sidebar = {
    navigation,
    session,
    onOpenHelp: () => openHelpCenter(),
    onOpenChecklist: checklistOffered
      ? () => setChecklistOpen(true)
      : undefined,
  };

  return (
    <div className="bg-app-canvas text-app-ink h-dvh overflow-hidden">
      <SkipLink />
      <div
        id="a11y-announcer"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className="sr-only"
      />
      <div
        id="a11y-announcer-assertive"
        role="alert"
        aria-live="assertive"
        aria-atomic="true"
        className="sr-only"
      />
      <div className="flex h-full w-full">
        <DesktopSidebar
          {...sidebar}
          collapsed={collapsed}
          onToggle={toggleCollapsed}
        />
        {sidebarOpen ? (
          <MobileSidebar {...sidebar} onClose={() => setSidebarOpen(false)} />
        ) : null}
        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar
            navigation={navigation}
            session={session}
            pageOwnsHeading={pageOwnsHeading}
            menus={menus}
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            onOpenSearch={openSearch}
            onOpenHelpCenter={openHelpCenter}
            onOpenShortcuts={openKeyboardShortcuts}
            onOpenChecklist={() => setChecklistOpen(true)}
            onSignOut={onSignOut}
          />
          <ServiceStatusBanner />
          <SectionTabs navigation={navigation} />
          <main
            id="main-content"
            tabIndex={-1}
            className={`min-h-0 flex-1 focus:outline-none ${
              active?.key === "chat" ? "overflow-hidden" : "overflow-auto"
            }`}
          >
            <PageHeadingContext.Provider value={setPageOwnsHeading}>
              <HelpCenterContext.Provider value={helpContext}>
                <RealtimeProvider>{children}</RealtimeProvider>
              </HelpCenterContext.Provider>
            </PageHeadingContext.Provider>
          </main>
        </div>
      </div>

      {searchOpen ? (
        <CommandPalette
          navigation={navigation}
          onClose={() => setSearchOpen(false)}
        />
      ) : null}
      {checklistOpen ? (
        <div className="fixed end-4 bottom-4 z-40 w-[calc(100vw-2rem)] max-w-[340px] sm:end-5 sm:bottom-5">
          <OnboardingChecklist
            session={session}
            state={onboarding}
            onStateChange={setOnboarding}
            onCollapse={() => setChecklistOpen(false)}
            onDismiss={() => {
              setChecklistOpen(false);
              setChecklistOffered(false);
            }}
          />
        </div>
      ) : null}
      <HelpCenterDrawer
        isOpen={helpOpen}
        onClose={() => setHelpOpen(false)}
        initialTopic={helpTopic}
        onOpenShortcuts={openKeyboardShortcuts}
        session={session}
      />
      <KeyboardShortcutsModal
        isOpen={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
    </div>
  );
}
