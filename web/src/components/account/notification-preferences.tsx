"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useFeatures } from "@/components/providers/features-provider";
import { useUser } from "@/components/providers/user-provider";
import {
  getNotificationPreferences,
  setNotificationPreferences,
} from "@/lib/api/gen/endpoints/notifications/notifications";
import type { NotificationCategory, NotificationPreferences } from "@/lib/api/gen/models";
import { NOTIFICATION_CATEGORIES } from "@/lib/notification-categories";
import { qk } from "@/lib/query-keys";

export function NotificationPreferencesCard() {
  const { user } = useUser();
  const { notifications: enabled } = useFeatures();
  const qc = useQueryClient();
  const queryKey = qk.notifications.preferences();
  const { data, isError, isFetching, refetch } = useQuery({
    queryKey,
    queryFn: ({ signal }) => getNotificationPreferences({ signal }),
    enabled,
  });
  const save = useMutation({
    mutationFn: (muted: NotificationCategory[]) => setNotificationPreferences({ muted }),
    onMutate: async (muted) => {
      await qc.cancelQueries({ queryKey });
      qc.setQueryData<NotificationPreferences>(queryKey, { muted });
    },
    onError: () => toast.error("Could not save the notification settings"),
    onSettled: () => qc.invalidateQueries({ queryKey }),
  });

  if (!enabled) return null;
  const muted = data?.muted ?? [];
  const categories = NOTIFICATION_CATEGORIES.filter((c) => user?.is_superuser || !c.adminOnly);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Notifications</CardTitle>
        <CardDescription>Select the messages that go to your inbox.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {isError && !data ? (
          <div className="flex items-center gap-2 text-sm text-destructive" role="alert">
            Failed to load the notification settings.
            <Button
              variant="outline"
              size="sm"
              disabled={isFetching}
              onClick={() => void refetch()}
            >
              Retry
            </Button>
          </div>
        ) : (
          categories.map((category) => (
            <div key={category.value} className="flex items-center justify-between gap-4">
              <div>
                <Label htmlFor={`notify-${category.value}`}>{category.label}</Label>
                <p className="text-sm text-muted-foreground">{category.description}</p>
              </div>
              <Switch
                id={`notify-${category.value}`}
                checked={!muted.includes(category.value)}
                disabled={!data || save.isPending}
                onCheckedChange={(on) =>
                  save.mutate(
                    on
                      ? muted.filter((value) => value !== category.value)
                      : [...muted, category.value],
                  )
                }
              />
            </div>
          ))
        )}
      </CardContent>
    </Card>
  );
}
