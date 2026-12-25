"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getUnreadCount } from "@/lib/api/gen/endpoints/notifications/notifications";
import { qk } from "@/lib/query-keys";
import { useEventStream } from "./use-event-stream";

/** The number of unread messages in the inbox of the user. */
export function useUnreadNotifications(enabled: boolean): number {
  const { data } = useQuery({
    queryKey: qk.notifications.unreadCount(),
    queryFn: ({ signal }) => getUnreadCount({ signal }),
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
    enabled,
  });
  return data?.unread ?? 0;
}

/** Read the inbox again when a message arrives or changes. */
export function useNotificationUpdates(enabled: boolean) {
  const qc = useQueryClient();
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: qk.notifications.all });
  };
  useEventStream({
    handlers: { "notification.updated": refresh },
    onReconnect: refresh,
    enabled,
  });
}
