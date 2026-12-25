"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { confirmAction } from "@/components/confirm-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { apiErrorDetail } from "@/lib/api/error-detail";
import {
  endMyOtherSessions,
  endMySession,
  listMySessions,
} from "@/lib/api/gen/endpoints/users/users";
import { deviceName } from "@/lib/device-name";

const QUERY_KEY = ["users", "me", "sessions"];

export function SessionsCard() {
  const qc = useQueryClient();
  const sessions = useQuery({
    queryKey: QUERY_KEY,
    queryFn: ({ signal }) => listMySessions({ signal }),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: QUERY_KEY });
  const onError = (error: unknown) =>
    toast.error(apiErrorDetail(error, "The session could not be ended."));
  const end = useMutation({
    mutationFn: (id: string) => endMySession(id),
    onError,
    onSettled: refresh,
  });
  const endOthers = useMutation({
    mutationFn: () => endMyOtherSessions(),
    onSuccess: ({ ended }) =>
      toast.success(ended === 1 ? "One session ended." : `${ended} sessions ended.`),
    onError,
    onSettled: refresh,
  });
  const others = sessions.data?.some((session) => !session.current);

  return (
    <Card>
      <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1.5">
          <CardTitle>Active sessions</CardTitle>
          <CardDescription>Browsers and apps that use your account.</CardDescription>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="sm:shrink-0"
          disabled={!others || endOthers.isPending}
          onClick={async () => {
            const confirmed = await confirmAction({
              title: "Log out all other sessions?",
              description:
                "Each other browser and app must log in again. API tokens and calendar links continue to work.",
              confirmLabel: "Log out",
            });
            if (confirmed) endOthers.mutate();
          }}
        >
          Log out all others
        </Button>
      </CardHeader>
      <CardContent className="text-sm">
        {sessions.isError && !sessions.data && (
          <div className="flex items-center gap-2 text-destructive" role="alert">
            Failed to load the sessions.
            <Button
              variant="outline"
              size="sm"
              disabled={sessions.isFetching}
              onClick={() => void sessions.refetch()}
            >
              Retry
            </Button>
          </div>
        )}
        {sessions.isPending && <p>Loading…</p>}
        <ul className="divide-y">
          {sessions.data?.map((session) => (
            <li key={session.id} className="flex items-center justify-between gap-4 py-3">
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-2 font-medium">
                  {deviceName(session.user_agent)}
                  {session.current && <Badge variant="secondary">This session</Badge>}
                </p>
                <p className="text-muted-foreground">
                  Last active {new Date(session.last_used_at).toLocaleString()} · Logged in{" "}
                  {new Date(session.created_at).toLocaleString()}
                </p>
              </div>
              {!session.current && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={end.isPending}
                  aria-label={`Log out ${deviceName(session.user_agent)}`}
                  onClick={() => end.mutate(session.id)}
                >
                  Log out
                </Button>
              )}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
