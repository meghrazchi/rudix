"use client";

import { CreditCard } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  type BillingCatalogPlan,
  type BillingInterval,
  type BillingSubscriptionResponse,
  createCheckoutSession,
  createPaymentsPortalSession,
  getBillingPlans,
  getBillingSubscription,
  isLiveSubscription,
  isSafeRedirectUrl,
  newIdempotencyKey,
  resumeSubscription,
} from "@/lib/api/billing";
import { queryKeys } from "@/lib/api/query";
import { CancelSubscriptionDialog } from "@/components/settings/billing/CancelSubscriptionDialog";
import { ChangePlanDialog } from "@/components/settings/billing/ChangePlanDialog";
import { PlanPicker } from "@/components/settings/billing/PlanPicker";
import { SubscriptionStatusBanner } from "@/components/settings/billing/SubscriptionStatusBanner";
import {
  readCheckoutReturn,
  redirectToProvider,
} from "@/components/settings/billing/redirect";

export const CHECKOUT_POLL_INTERVAL_MS = 2000;
export const CHECKOUT_POLL_TIMEOUT_MS = 30_000;

/**
 * Plans, subscription status, checkout, plan change, cancel and resume (0.9.0, R09-03).
 * Renders nothing while payments are off (`payments_enabled: false`), so the tab looks
 * as before. Viewing needs billing:view; every action needs billing:manage.
 */
export function PaymentsSection({ canManage }: { canManage: boolean }) {
  const t = useTranslations("settings.billing.payments");
  const queryClient = useQueryClient();
  const [checkoutReturn] = useState(readCheckoutReturn);
  const [pollDeadline, setPollDeadline] = useState<number | null>(() =>
    checkoutReturn === "success" ? Date.now() + CHECKOUT_POLL_TIMEOUT_MS : null,
  );
  const [pollOutcome, setPollOutcome] = useState<
    "confirmed" | "pending" | null
  >(null);
  const [interval, setBillingInterval] = useState<BillingInterval>("month");
  const [changing, setChanging] = useState<BillingCatalogPlan | null>(null);
  const [canceling, setCanceling] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const invalidated = useRef(false);

  const subscriptionQuery = useQuery({
    queryKey: queryKeys.billing.subscription,
    queryFn: getBillingSubscription,
    retry: false,
    refetchInterval: (query) => {
      if (pollDeadline === null) return false;
      const live = isLiveSubscription(query.state.data?.subscription);
      return !live && Date.now() < pollDeadline
        ? CHECKOUT_POLL_INTERVAL_MS
        : false;
    },
  });
  const paymentsEnabled = subscriptionQuery.data?.payments_enabled === true;
  const plansQuery = useQuery({
    queryKey: queryKeys.billing.plans,
    queryFn: getBillingPlans,
    enabled: paymentsEnabled,
    retry: false,
  });
  const subscription = subscriptionQuery.data?.subscription ?? null;
  const live = isLiveSubscription(subscription);

  useEffect(() => {
    if (pollDeadline === null || invalidated.current) return;
    const finish = (outcome: "confirmed" | "pending") => {
      invalidated.current = true;
      setPollOutcome(outcome);
      setPollDeadline(null);
      void queryClient.invalidateQueries({ queryKey: queryKeys.billing.all });
    };
    if (live) {
      finish("confirmed");
      return;
    }
    const remaining = pollDeadline - Date.now();
    const timer = window.setTimeout(
      () => finish("pending"),
      Math.max(0, remaining),
    );
    return () => window.clearTimeout(timer);
  }, [live, pollDeadline, queryClient]);

  const applyResult = (result: BillingSubscriptionResponse) => {
    queryClient.setQueryData(queryKeys.billing.subscription, result);
    void queryClient.invalidateQueries({ queryKey: queryKeys.billing.all });
  };

  const checkout = useMutation({
    mutationFn: (plan: BillingCatalogPlan) =>
      createCheckoutSession(
        { plan_key: plan.plan_key, interval },
        newIdempotencyKey(),
      ),
    onSuccess: (session) => {
      if (!isSafeRedirectUrl(session.url)) {
        setNotice(t("checkoutUnsafe"));
        return;
      }
      redirectToProvider(session.url);
    },
    onError: (error) =>
      setNotice(`${t("checkoutFailed")} ${getApiErrorMessage(error)}`),
  });
  const portal = useMutation({
    mutationFn: createPaymentsPortalSession,
    onSuccess: (session) => {
      if (!isSafeRedirectUrl(session.url)) {
        setNotice(t("portalUnsafe"));
        return;
      }
      redirectToProvider(session.url);
    },
    onError: (error) =>
      setNotice(`${t("portalFailed")} ${getApiErrorMessage(error)}`),
  });
  const resume = useMutation({
    mutationFn: () => resumeSubscription(newIdempotencyKey()),
    onSuccess: applyResult,
    onError: (error) => setNotice(getApiErrorMessage(error)),
  });

  if (!paymentsEnabled) return null;

  const onSelect = (plan: BillingCatalogPlan) => {
    setNotice(null);
    if (live) {
      setChanging(plan);
    } else {
      checkout.mutate(plan);
    }
  };

  return (
    <section
      className="space-y-4 rounded-2xl border border-[#c7c4d8] bg-white p-6 shadow-sm"
      aria-label={t("title")}
    >
      <div className="flex items-center gap-3">
        <CreditCard size={20} className="text-[#3525cd]" aria-hidden="true" />
        <h2 className="text-lg font-semibold text-[#1b1b24]">{t("title")}</h2>
      </div>
      <p className="text-sm text-[#5c5871]">{t("subtitle")}</p>

      {checkoutReturn === "cancel" && (
        <p role="status" className="text-sm text-[#5c5871]">
          {t("checkoutCancelled")}
        </p>
      )}
      {pollDeadline !== null && (
        <p role="status" className="text-sm text-[#5c5871]">
          {t("checkoutPending")}
        </p>
      )}
      {pollOutcome && (
        <p role="status" className="text-sm font-semibold text-[#1b1b24]">
          {pollOutcome === "confirmed"
            ? t("checkoutConfirmed")
            : t("checkoutStillPending")}
        </p>
      )}
      {notice && (
        <p role="alert" className="text-sm text-red-700">
          {notice}
        </p>
      )}

      {subscription && live && (
        <SubscriptionStatusBanner
          subscription={subscription}
          canManage={canManage}
          onResume={() => resume.mutate()}
          resuming={resume.isPending}
        />
      )}

      {plansQuery.isLoading ? (
        <p className="text-sm text-[#5c5871]">{t("loading")}</p>
      ) : plansQuery.isError ? (
        <p role="alert" className="text-sm text-red-700">
          {getApiErrorMessage(plansQuery.error)}
        </p>
      ) : (
        <PlanPicker
          plans={plansQuery.data?.plans ?? []}
          interval={interval}
          onIntervalChange={setBillingInterval}
          currentPlanKey={live ? subscription.plan_key : null}
          currentInterval={live ? subscription.interval : null}
          hasSubscription={live}
          canManage={canManage}
          busyPlanKey={
            checkout.isPending ? (checkout.variables?.plan_key ?? null) : null
          }
          onSelect={onSelect}
        />
      )}

      {canManage && live && (
        <div className="flex flex-wrap items-center gap-4">
          <button
            type="button"
            onClick={() => {
              setNotice(null);
              portal.mutate();
            }}
            disabled={portal.isPending}
            className="text-sm font-semibold text-[#3525cd] hover:underline disabled:opacity-60"
          >
            {portal.isPending ? t("portalOpening") : t("managePortal")}
          </button>
          {!subscription.cancel_at_period_end && (
            <button
              type="button"
              onClick={() => setCanceling(true)}
              className="text-sm font-semibold text-red-700 hover:underline"
            >
              {t("cancel")}
            </button>
          )}
        </div>
      )}

      {changing && (
        <ChangePlanDialog
          plan={changing}
          interval={interval}
          onClose={() => setChanging(null)}
          onChanged={(result) => {
            setChanging(null);
            applyResult(result);
          }}
        />
      )}
      {canceling && subscription && (
        <CancelSubscriptionDialog
          subscription={subscription}
          onClose={() => setCanceling(false)}
          onCanceled={(result) => {
            setCanceling(false);
            applyResult(result);
          }}
        />
      )}
    </section>
  );
}
