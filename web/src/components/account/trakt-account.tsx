"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { confirmAction } from "@/components/confirm-dialog";
import { useFeatures } from "@/components/providers/features-provider";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { apiErrorDetail } from "@/lib/api/error-detail";
import {
  checkMyTraktConnection,
  deleteMyTraktConnection,
  getMyTraktAccount,
  startMyTraktConnection,
} from "@/lib/api/gen/endpoints/trakt/trakt";
import type { TraktAccountRead, TraktCodeRead } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";

const STATUS_TEXT = {
  none: "No account is connected.",
  connected: "Your account is connected.",
  lost: "Trakt ended the connection. Connect your account again.",
};

export function TraktAccountCard() {
  const { trakt } = useFeatures();
  const qc = useQueryClient();
  const queryKey = qk.trakt();
  const [code, setCode] = React.useState<TraktCodeRead | null>(null);
  const account = useQuery({
    queryKey,
    queryFn: ({ signal }) => getMyTraktAccount({ signal }),
    enabled: trakt,
  });
  const start = useMutation({
    mutationFn: () => startMyTraktConnection(),
    onSuccess: setCode,
    onError: (error) => toast.error(apiErrorDetail(error, "Trakt could not be reached.")),
  });
  const disconnect = useMutation({
    mutationFn: () => deleteMyTraktConnection(),
    onError: () => toast.error("The account could not be disconnected."),
    onSettled: () => qc.invalidateQueries({ queryKey }),
  });

  if (!trakt) return null;
  const status = account.data?.status;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Trakt</CardTitle>
        <CardDescription>
          Import what you watched from your Trakt account. MiraMedia does not change Trakt.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {account.isError && !account.data ? (
          <div className="flex items-center gap-2 text-destructive" role="alert">
            Failed to load the Trakt connection.
            <Button
              variant="outline"
              size="sm"
              disabled={account.isFetching}
              onClick={() => void account.refetch()}
            >
              Retry
            </Button>
          </div>
        ) : code ? (
          <WaitForCode
            code={code}
            onConnected={(connected) => {
              qc.setQueryData<TraktAccountRead>(queryKey, connected);
              setCode(null);
              toast.success("Trakt is connected. The next viewing sync run reads your plays.");
            }}
            onStop={() => setCode(null)}
          />
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-4">
            <p role={status === "lost" ? "alert" : undefined}>
              {status ? STATUS_TEXT[status] : "Loading…"}
            </p>
            <div className="flex gap-2">
              {status !== "connected" && (
                <Button
                  size="sm"
                  disabled={!status || start.isPending}
                  onClick={() => start.mutate()}
                >
                  Connect
                </Button>
              )}
              {(status === "connected" || status === "lost") && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={disconnect.isPending}
                  onClick={async () => {
                    const confirmed = await confirmAction({
                      title: "Disconnect Trakt?",
                      description: "Plays that were already imported stay in MiraMedia.",
                      confirmLabel: "Disconnect",
                    });
                    if (confirmed) disconnect.mutate();
                  }}
                >
                  Disconnect
                </Button>
              )}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** Show the code, and ask Trakt until the user entered it. */
function WaitForCode({
  code,
  onConnected,
  onStop,
}: {
  code: TraktCodeRead;
  onConnected: (account: TraktAccountRead) => void;
  onStop: () => void;
}) {
  const [error, setError] = React.useState<string | null>(null);
  const connected = React.useEffectEvent(onConnected);

  React.useEffect(() => {
    const stop = new AbortController();
    const end = Date.now() + code.expires_in * 1000;
    let timer: ReturnType<typeof setTimeout>;
    const check = async () => {
      if (Date.now() > end) {
        setError("The code is too old. Start again.");
        return;
      }
      try {
        const account = await checkMyTraktConnection(
          { device_code: code.device_code },
          { signal: stop.signal },
        );
        if (stop.signal.aborted) return;
        if (account.status === "connected") {
          connected(account);
          return;
        }
      } catch (e) {
        if (stop.signal.aborted) return;
        setError(apiErrorDetail(e, "Trakt could not be reached. Start again."));
        return;
      }
      timer = setTimeout(check, code.interval * 1000);
    };
    timer = setTimeout(check, code.interval * 1000);
    return () => {
      stop.abort();
      clearTimeout(timer);
    };
  }, [code]);

  return (
    <div className="space-y-3">
      {error ? (
        <p role="alert">{error}</p>
      ) : (
        <>
          <p>
            Open{" "}
            <a
              href={code.verification_url}
              target="_blank"
              rel="noopener noreferrer"
              className="underline"
            >
              {code.verification_url.replace(/^https:\/\//, "")}
            </a>{" "}
            and enter this code:
          </p>
          <p className="font-mono text-2xl tracking-widest">{code.user_code}</p>
          <p role="status" className="text-muted-foreground">
            Waiting for Trakt…
          </p>
        </>
      )}
      <Button variant="outline" size="sm" onClick={onStop}>
        {error ? "Close" : "Cancel"}
      </Button>
    </div>
  );
}
