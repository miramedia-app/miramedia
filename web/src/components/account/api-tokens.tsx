"use client";

import { confirmAction } from "@/components/confirm-dialog";
import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Copy, KeyRound, LoaderCircle, Plus, Trash2 } from "lucide-react";
import { copyToClipboard } from "@/lib/utils";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiError } from "@/lib/api/fetch";
import { createMyToken, listMyTokens, revokeMyToken } from "@/lib/api/gen/endpoints/users/users";
import type { ApiTokenCreate, ApiTokenRead } from "@/lib/api/gen/models";

const TOKEN_QUERY_KEY = ["users", "me", "tokens"] as const;

const LIST_LOAD_FAILURE = "Could not load API tokens";
const LIST_LOAD_FAILURE_DETAIL = "The list request failed. Use Retry to load the list again.";
const LIST_REFRESH_FAILURE_DETAIL =
  "The list could not be refreshed. Tokens from the last successful load stay on this page. Use Retry to load the list again.";
const CREATE_FAILURE = "Failed to create token";
const CREATE_TRANSPORT_FAILURE =
  "The create request did not finish. Refresh the list and inspect it before you create another token. If a token was created, this page does not have its one-time value.";
const CREATE_REFRESH_FAILURE =
  "The token was created, but the list did not refresh. Use Retry to load the list again.";
const REVOKE_FAILURE = "Failed to revoke token";
const REVOKE_TRANSPORT_FAILURE =
  "The revoke request did not finish. Refresh the list and check the token before you act on it.";
const REVOKE_REFRESH_FAILURE =
  "The token was revoked, but the list did not refresh. Use Retry to load the list again.";

const API_TOKEN_SCOPE_OPTIONS: { value: string; label: string }[] = [
  {
    value: "library:read",
    label: "Library read — catalog, queue, requests, watchlists, notifications, own progress",
  },
  {
    value: "library:write",
    label: "Library write — add, change, and delete titles; watchlists; requests; subtitles",
  },
  {
    value: "downloads:write",
    label: "Downloads write — search, start and control torrents, imports",
  },
  { value: "playback:write", label: "Playback write — own progress and watched state" },
  { value: "ops:read", label: "Ops read — health details, logs, updates, metrics, job history" },
  {
    value: "settings:write",
    label:
      "Settings write — read and change all settings and indexers (full control of the server)",
  },
];

function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString();
}

function FailureNotice({
  message,
  onDismiss,
  className,
}: {
  message: string;
  onDismiss: () => void;
  className?: string;
}) {
  return (
    <Alert variant="destructive" className={className}>
      <AlertDescription>
        <p>{message}</p>
        <Button variant="outline" size="sm" className="mt-2" onClick={onDismiss}>
          Dismiss
        </Button>
      </AlertDescription>
    </Alert>
  );
}

export function ApiTokens() {
  const qc = useQueryClient();
  const tokensQuery = useQuery({
    queryKey: TOKEN_QUERY_KEY,
    queryFn: async ({ signal }) => {
      try {
        return await listMyTokens({ signal });
      } catch (err) {
        if (err instanceof ApiError) throw new Error("Failed to load API tokens");
        throw err;
      }
    },
  });
  const tokens = tokensQuery.data;
  const loading = tokensQuery.isPending;
  const listFailed = tokensQuery.isError;

  const [createOpen, setCreateOpen] = React.useState(false);
  const [creating, setCreating] = React.useState(false);
  const [createFailure, setCreateFailure] = React.useState<string | null>(null);
  const [newName, setNewName] = React.useState("");
  const [newExpiresAt, setNewExpiresAt] = React.useState("");
  const [selectedScopes, setSelectedScopes] = React.useState<string[]>([]);

  const [revealedToken, setRevealedToken] = React.useState<string | null>(null);
  const [revealedName, setRevealedName] = React.useState("");
  const [revealedScopes, setRevealedScopes] = React.useState<string[]>([]);

  const [revoking, setRevoking] = React.useState<Record<string, boolean>>({});
  const [revokeFailureById, setRevokeFailureById] = React.useState<Record<string, string>>({});

  function clearRevokeFailure(tokenId: string) {
    setRevokeFailureById((current) => {
      if (!(tokenId in current)) return current;
      const next = { ...current };
      delete next[tokenId];
      return next;
    });
  }

  function showRevokeFailure(tokenId: string, message: string) {
    setRevokeFailureById((current) => ({ ...current, [tokenId]: message }));
  }

  async function refreshTokenList() {
    await qc.invalidateQueries({ queryKey: TOKEN_QUERY_KEY });
    return qc.getQueryState(TOKEN_QUERY_KEY)?.status !== "error";
  }

  function toggleScope(scope: string, checked: boolean) {
    setSelectedScopes((prev) => (checked ? [...prev, scope] : prev.filter((s) => s !== scope)));
  }

  async function create() {
    if (!newName.trim()) {
      toast.error("Name is required");
      return;
    }
    setCreateFailure(null);
    setCreating(true);
    try {
      const body: ApiTokenCreate = {
        name: newName.trim(),
        scopes: selectedScopes,
      };
      if (newExpiresAt) body.expires_at = new Date(newExpiresAt).toISOString();
      let created: Awaited<ReturnType<typeof createMyToken>>;
      try {
        created = await createMyToken(body);
        if (!created) {
          setCreateFailure(CREATE_FAILURE);
          return;
        }
      } catch (err) {
        setCreateFailure(err instanceof ApiError ? CREATE_FAILURE : CREATE_TRANSPORT_FAILURE);
        return;
      }
      setRevealedToken(created.token);
      setRevealedName(created.name);
      setRevealedScopes(created.scopes);
      setCreateOpen(false);
      setNewName("");
      setNewExpiresAt("");
      setSelectedScopes([]);
      if (!(await refreshTokenList())) toast.error(CREATE_REFRESH_FAILURE);
    } finally {
      setCreating(false);
    }
  }

  async function revoke(token: ApiTokenRead) {
    const confirmed = await confirmAction({
      title: `Revoke token "${token.name}"?`,
      description: "Programs that use this token lose access. This cannot be undone.",
      confirmLabel: "Revoke",
      destructive: true,
    });
    if (!confirmed) return;
    clearRevokeFailure(token.id);
    setRevoking((r) => ({ ...r, [token.id]: true }));
    try {
      try {
        await revokeMyToken(token.id);
      } catch (err) {
        showRevokeFailure(
          token.id,
          err instanceof ApiError ? REVOKE_FAILURE : REVOKE_TRANSPORT_FAILURE,
        );
        return;
      }
      toast.success(`Revoked "${token.name}"`);
      if (!(await refreshTokenList())) toast.error(REVOKE_REFRESH_FAILURE);
    } finally {
      // Delete the key rather than setting it to false — otherwise the
      // record grows unbounded across the session as tokens come and go.
      setRevoking((r) => {
        const next = { ...r };
        delete next[token.id];
        return next;
      });
    }
  }

  async function copyTokenToClipboard() {
    if (!revealedToken) return;
    try {
      await copyToClipboard(revealedToken);
      toast.success("Copied to clipboard");
    } catch {
      toast.error("Clipboard access denied");
    }
  }

  return (
    <>
      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-4">
          <div>
            <CardTitle>API Tokens</CardTitle>
            <CardDescription>
              Personal access tokens for headless API use. Send as{" "}
              <code className="rounded bg-muted px-1 py-0.5 text-xs">
                Authorization: Bearer mm_…
              </code>
              . Choose scopes at creation — existing tokens without scopes no longer work after
              upgrade.
            </CardDescription>
          </div>
          <Button size="sm" className="gap-1" onClick={() => setCreateOpen(true)}>
            <Plus className="h-4 w-4" />
            Add Token
          </Button>
        </CardHeader>
        <CardContent>
          {loading ? (
            <div
              className="flex items-center justify-center py-8"
              role="status"
              aria-busy="true"
              aria-label="Loading API tokens"
            >
              <LoaderCircle className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : (
            <div className="space-y-3">
              {listFailed ? (
                <Alert variant="destructive">
                  <AlertTitle>{LIST_LOAD_FAILURE}</AlertTitle>
                  <AlertDescription>
                    <p>
                      {tokensQuery.isRefetchError
                        ? LIST_REFRESH_FAILURE_DETAIL
                        : LIST_LOAD_FAILURE_DETAIL}
                    </p>
                    <Button
                      variant="outline"
                      size="sm"
                      className="mt-2"
                      onClick={() => void tokensQuery.refetch()}
                    >
                      Retry
                    </Button>
                  </AlertDescription>
                </Alert>
              ) : null}
              {tokens && tokens.length > 0 ? (
                <ul className="space-y-3">
                  {tokens.map((token) => (
                    <li
                      key={token.id}
                      className="flex flex-col gap-3 rounded-lg border p-4 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <KeyRound className="h-4 w-4 text-muted-foreground" />
                          <span className="font-medium">{token.name}</span>
                          <Badge variant="outline" className="font-mono text-xs">
                            …{token.preview}
                          </Badge>
                          {token.expires_at && new Date(token.expires_at) < new Date() && (
                            <Badge variant="destructive" className="text-xs">
                              Expired
                            </Badge>
                          )}
                        </div>
                        {token.scopes?.length ? (
                          <div className="mt-2 flex flex-wrap gap-1">
                            {token.scopes.map((scope) => (
                              <Badge key={scope} variant="secondary" className="font-mono text-xs">
                                {scope}
                              </Badge>
                            ))}
                          </div>
                        ) : (
                          <p className="mt-1 text-xs text-muted-foreground">
                            No scopes — cannot call API routes
                          </p>
                        )}
                        <div className="mt-1 flex flex-wrap gap-x-4 text-xs text-muted-foreground">
                          <span>Created {formatDate(token.created_at)}</span>
                          <span>Last used {formatDate(token.last_used_at)}</span>
                          {token.expires_at && <span>Expires {formatDate(token.expires_at)}</span>}
                        </div>
                        {revokeFailureById[token.id] ? (
                          <FailureNotice
                            className="mt-3"
                            message={revokeFailureById[token.id]}
                            onDismiss={() => clearRevokeFailure(token.id)}
                          />
                        ) : null}
                      </div>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="self-end sm:self-auto"
                        onClick={() => void revoke(token)}
                        disabled={revoking[token.id]}
                        aria-label="Revoke token"
                      >
                        {revoking[token.id] ? (
                          <LoaderCircle className="h-4 w-4 animate-spin" />
                        ) : (
                          <Trash2 className="h-4 w-4 text-muted-foreground" />
                        )}
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : listFailed ? null : (
                <p className="py-4 text-sm text-muted-foreground">No API tokens yet.</p>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create API Token</DialogTitle>
            <DialogDescription>
              Give the token a memorable name and select allowed scopes. The plaintext value is
              shown once after creation.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="token-name">Name</Label>
              <Input
                id="token-name"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="e.g. Home Assistant"
                maxLength={120}
              />
            </div>
            <div className="space-y-2">
              <Label>Scopes</Label>
              <ul className="space-y-2 rounded-md border p-3">
                {API_TOKEN_SCOPE_OPTIONS.map((option) => (
                  <li key={option.value} className="flex items-start gap-2">
                    <Checkbox
                      id={`scope-${option.value}`}
                      checked={selectedScopes.includes(option.value)}
                      onCheckedChange={(checked) => toggleScope(option.value, checked === true)}
                    />
                    <label
                      htmlFor={`scope-${option.value}`}
                      className="cursor-pointer text-sm leading-snug"
                    >
                      <span className="font-mono text-xs">{option.value}</span>
                      <span className="block text-muted-foreground">{option.label}</span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
            <div className="space-y-2">
              <Label htmlFor="token-expires">Expires (optional)</Label>
              <Input
                id="token-expires"
                type="datetime-local"
                value={newExpiresAt}
                onChange={(e) => setNewExpiresAt(e.target.value)}
              />
              <p className="text-xs text-muted-foreground">Leave empty for a non-expiring token.</p>
            </div>
            {createFailure ? (
              <FailureNotice message={createFailure} onDismiss={() => setCreateFailure(null)} />
            ) : null}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)} disabled={creating}>
              Cancel
            </Button>
            <Button onClick={() => void create()} disabled={creating}>
              {creating && <LoaderCircle className="mr-1 h-4 w-4 animate-spin" />}
              Create
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={revealedToken !== null}
        onOpenChange={(o) => {
          if (!o) setRevealedToken(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Token Created</DialogTitle>
            <DialogDescription>Save this token now. It will not be shown again.</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label>{revealedName}</Label>
            {revealedScopes.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {revealedScopes.map((scope) => (
                  <Badge key={scope} variant="secondary" className="font-mono text-xs">
                    {scope}
                  </Badge>
                ))}
              </div>
            )}
            <div className="flex items-center gap-2">
              <Input value={revealedToken ?? ""} readOnly className="font-mono text-xs" />
              <Button
                variant="outline"
                size="icon"
                className="shrink-0"
                onClick={() => void copyTokenToClipboard()}
                aria-label="Copy"
              >
                <Copy className="h-4 w-4" />
              </Button>
            </div>
          </div>
          <DialogFooter>
            <Button onClick={() => setRevealedToken(null)}>Done</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
