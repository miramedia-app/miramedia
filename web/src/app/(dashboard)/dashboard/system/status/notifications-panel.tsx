"use client";

import { useQuery } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { StatusPill, type StatusTone } from "@/components/ui/status-pill";
import { getDiagnosticsNotifications } from "@/lib/api/gen/endpoints/diagnostics/diagnostics";
import type {
  DiagnosticsNotificationDelivery as NotificationDeliveryReport,
  DiagnosticsNotificationProvider as NotificationProvider,
  DiagnosticsNotificationSuppression as NotificationSuppression,
} from "@/lib/api/gen/models";
import {
  STATUS_ERROR_MESSAGE,
  NOTIFICATION_DELIVERY_NOTES,
  NOTIFICATION_DELIVERY_UNKNOWN,
  NOTIFICATION_READER_NOT_ALIGNED,
  formatAgeSeconds,
  notificationConfigurationText,
  notificationDeliveryLabel,
  notificationDeliveryText,
  notificationProviderLabel,
  notificationStoredOutcomeText,
  notificationsPollInterval,
  suppressionLabel,
  suppressionText,
} from "@/lib/status";
import { qk } from "@/lib/query-keys";

const DELIVERY_TONE: Record<NotificationProvider["delivery"], StatusTone> = {
  success: "default",
  failure: "destructive",
  stale: "secondary",
  unknown: "secondary",
};

/** Show the server timestamp. Do not use this value to choose delivery state. */
function formatObservedAt(value: string | null | undefined): string {
  if (value == null || value === "") return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString();
}

function observedLine(observedAt: string | null, ageSeconds: number | null): string {
  if (observedAt == null) return "Not observed";
  const age = ageSeconds == null ? "" : ` (${formatAgeSeconds(ageSeconds)} before the read)`;
  return `Observed ${formatObservedAt(observedAt)}${age}`;
}

function ProviderRow({
  provider,
  staleAfterSeconds,
}: {
  provider: NotificationProvider;
  staleAfterSeconds: number;
}) {
  return (
    <li
      data-provider={provider.provider_id}
      className="flex min-w-0 flex-col gap-1 rounded-lg px-3 py-2 ring-1 ring-foreground/10"
    >
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium">{notificationProviderLabel(provider.provider_id)}</p>
        {provider.configuration === "disabled" ? (
          <StatusPill status="disabled" />
        ) : (
          <StatusPill
            status={provider.delivery}
            label={notificationDeliveryLabel(provider.delivery)}
            variant={DELIVERY_TONE[provider.delivery]}
          />
        )}
      </div>
      <p className="text-sm break-words">{notificationDeliveryText(provider, staleAfterSeconds)}</p>
      <p className="text-xs text-muted-foreground">
        {notificationConfigurationText(provider.configuration)}
      </p>
      <p className="text-xs text-muted-foreground">
        Last adapter result: {notificationStoredOutcomeText(provider.stored_outcome)}
      </p>
      {provider.error_class ? (
        <p className="text-xs break-words text-muted-foreground">
          Error class: <span className="font-mono">{provider.error_class}</span>. This is the
          exception class, not the error text.
        </p>
      ) : null}
      <p className="text-xs text-muted-foreground">
        {observedLine(provider.observed_at, provider.age_seconds)}
      </p>
      {provider.attempt_revision != null ? (
        <p className="text-xs text-muted-foreground">
          Settings revision {provider.attempt_revision}
          {provider.revision_matches === false ? " (not the current revision)" : ""}
        </p>
      ) : null}
    </li>
  );
}

function SuppressionRow({
  suppression,
  staleAfterSeconds,
}: {
  suppression: NotificationSuppression;
  staleAfterSeconds: number;
}) {
  return (
    <div
      data-provider="suppression"
      className="flex min-w-0 flex-col gap-1 rounded-lg px-3 py-2 ring-1 ring-foreground/10"
    >
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium">Last suppressed duplicate</p>
        <StatusPill
          status={suppression.state}
          label={suppressionLabel(suppression.state)}
          variant="secondary"
        />
      </div>
      <p className="text-sm break-words">{suppressionText(suppression.state, staleAfterSeconds)}</p>
      <p className="text-xs text-muted-foreground">
        {observedLine(suppression.observed_at, suppression.age_seconds)}
      </p>
    </div>
  );
}

export function StatusNotificationsPanel({ enabled }: { enabled: boolean }) {
  const query = useQuery({
    queryKey: qk.diagnostics.notifications(),
    enabled,
    refetchInterval: notificationsPollInterval(enabled),
    refetchIntervalInBackground: false,
    // A failed poll must hide the cached report at once; the next poll is the retry.
    retry: false,
    queryFn: ({ signal }): Promise<NotificationDeliveryReport> =>
      getDiagnosticsNotifications({ signal }),
  });

  const retry = (
    <Button variant="outline" size="sm" disabled={query.isFetching} onClick={() => query.refetch()}>
      Retry
    </Button>
  );

  // An error hides any cached report: a previous success is not current.
  if (query.isError) {
    return (
      <Alert variant="destructive">
        <AlertTitle>Failed to load notification delivery health</AlertTitle>
        <AlertDescription className="flex flex-wrap items-center gap-2">
          {STATUS_ERROR_MESSAGE}
          {retry}
        </AlertDescription>
      </Alert>
    );
  }

  if (query.isPending) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <LoaderCircle className="h-4 w-4 animate-spin" />
        Loading notification delivery health…
      </div>
    );
  }

  const report = query.data;
  if (report.status !== "ok" || report.providers == null || report.suppression == null) {
    return (
      <Alert>
        <AlertTitle>Notification delivery health unknown</AlertTitle>
        <AlertDescription className="flex flex-wrap items-center gap-2">
          {NOTIFICATION_DELIVERY_UNKNOWN}
          {retry}
        </AlertDescription>
      </Alert>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-col gap-1">
        {NOTIFICATION_DELIVERY_NOTES.map((note) => (
          <p key={note} className="text-sm text-muted-foreground">
            {note}
          </p>
        ))}
      </div>
      {report.reader_aligned === false ? (
        <p className="text-sm break-words">{NOTIFICATION_READER_NOT_ALIGNED}</p>
      ) : null}
      <section className="flex min-w-0 flex-col gap-2">
        <h2 className="text-sm font-medium">External providers</h2>
        <ul className="grid min-w-0 gap-2 lg:grid-cols-2">
          {report.providers.map((provider) => (
            <ProviderRow
              key={provider.provider_id}
              provider={provider}
              staleAfterSeconds={report.stale_after_seconds}
            />
          ))}
        </ul>
      </section>
      <section className="flex min-w-0 flex-col gap-2">
        <h2 className="text-sm font-medium">Duplicate suppression</h2>
        <SuppressionRow
          suppression={report.suppression}
          staleAfterSeconds={report.stale_after_seconds}
        />
      </section>
      <p className="text-xs text-muted-foreground">
        Settings revision {report.settings_revision ?? "—"}; this server{" "}
        {report.reader_revision ?? "—"}.
      </p>
    </div>
  );
}
