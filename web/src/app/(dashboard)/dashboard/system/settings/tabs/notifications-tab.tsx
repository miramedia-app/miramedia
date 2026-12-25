"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Separator } from "@/components/ui/separator";
import { SecretInput } from "@/components/ui/secret-input";
import { NullableInput } from "@/components/ui/nullable-input";
import { TestButton } from "@/components/ui/test-button";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import { csvToArray, type AnyObj, type SetPath } from "../_shared";

export function NotificationsTab({
  notifications,
  setNotificationsPath,
}: {
  notifications: AnyObj;
  setNotificationsPath: SetPath;
}) {
  const not = notifications;
  const native = (not.native as AnyObj | undefined) ?? {};
  const email = (not.email_notifications as AnyObj | undefined) ?? {};
  const smtp = (not.smtp_config as AnyObj | undefined) ?? {};
  const gotify = (not.gotify as AnyObj | undefined) ?? {};
  const ntfy = (not.ntfy as AnyObj | undefined) ?? {};
  const pushover = (not.pushover as AnyObj | undefined) ?? {};
  const webhook = (not.webhook as AnyObj | undefined) ?? {};
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Notification Settings</CardTitle>
          <CardDescription>Shared settings applied to all notification providers.</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="space-y-2">
            <Label>
              Subject Prefix
              <OverrideMarker path={["notifications", "subject_prefix"]} />
            </Label>
            <Input
              aria-label="Subject Prefix"
              value={String(not.subject_prefix ?? "")}
              onChange={(e) => setNotificationsPath(["subject_prefix"], e.target.value)}
              placeholder="[MiraMedia]"
            />
            <p className="text-xs text-muted-foreground">
              Optional. Prepended to every external notification title. Empty = no prefix.
            </p>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <div>
              <CardTitle>
                Native Notifications
                <OverrideMarker path={["notifications", "native", "enabled"]} />
              </CardTitle>
              <CardDescription>
                In-app notifications page and bell icon. Each user has an own inbox. Disabling hides
                the page and stops storing messages.
              </CardDescription>
            </div>
            <Switch
              aria-label="Native Notifications"
              checked={Boolean(native.enabled ?? true)}
              onCheckedChange={(v) => setNotificationsPath(["native", "enabled"], v)}
            />
          </div>
        </CardHeader>
        <CardContent>
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Retention (days)"
              path={["notifications", "native", "retention_days"]}
              section={notifications}
              set={setNotificationsPath}
              min={0}
              hint="Read notifications older than this are auto-deleted daily. Unread notifications are never deleted. 0 keeps all notifications."
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>
              Email
              <OverrideMarker path={["notifications", "email_notifications", "enabled"]} />
            </CardTitle>
            <div className="flex items-center gap-2">
              <TestButton integration="smtp" getConfig={() => smtp} />
              <Switch
                aria-label="Email"
                checked={Boolean(email.enabled)}
                onCheckedChange={(v) => setNotificationsPath(["email_notifications", "enabled"], v)}
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>
                SMTP Host
                <OverrideMarker path={["notifications", "smtp_config", "smtp_host"]} />
              </Label>
              <Input
                aria-label="SMTP Host"
                value={String(smtp.smtp_host ?? "")}
                onChange={(e) => setNotificationsPath(["smtp_config", "smtp_host"], e.target.value)}
              />
            </div>
            <NumberField
              label="SMTP Port"
              path={["notifications", "smtp_config", "smtp_port"]}
              section={notifications}
              set={setNotificationsPath}
              min={1}
              max={65535}
            />
            <div className="space-y-2">
              <Label>
                SMTP User
                <OverrideMarker path={["notifications", "smtp_config", "smtp_user"]} />
              </Label>
              <Input
                aria-label="SMTP User"
                value={String(smtp.smtp_user ?? "")}
                onChange={(e) => setNotificationsPath(["smtp_config", "smtp_user"], e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label>
                SMTP Password
                <OverrideMarker path={["notifications", "smtp_config", "smtp_password"]} />
              </Label>
              <SecretInput
                aria-label="SMTP Password"
                value={String(smtp.smtp_password ?? "")}
                onValueChange={(v) => setNotificationsPath(["smtp_config", "smtp_password"], v)}
              />
            </div>
            <div className="space-y-2">
              <Label>
                From Email
                <OverrideMarker path={["notifications", "smtp_config", "from_email"]} />
              </Label>
              <Input
                aria-label="From Email"
                value={String(smtp.from_email ?? "")}
                onChange={(e) =>
                  setNotificationsPath(["smtp_config", "from_email"], e.target.value)
                }
              />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Switch
              aria-label="Use TLS"
              checked={Boolean(smtp.use_tls)}
              onCheckedChange={(v) => setNotificationsPath(["smtp_config", "use_tls"], v)}
            />
            <Label>
              Use TLS <OverrideMarker path={["notifications", "smtp_config", "use_tls"]} />
            </Label>
          </div>
          {Boolean(smtp.use_tls) && (
            <div className="space-y-2">
              <div className="flex items-center gap-2">
                <Switch
                  id="smtp-allow-self-signed"
                  checked={Boolean(smtp.allow_self_signed)}
                  onCheckedChange={(v) =>
                    setNotificationsPath(["smtp_config", "allow_self_signed"], v)
                  }
                />
                <Label htmlFor="smtp-allow-self-signed">
                  Allow self-signed certificate{" "}
                  <OverrideMarker path={["notifications", "smtp_config", "allow_self_signed"]} />
                </Label>
              </div>
              <p className="text-xs text-muted-foreground">
                Skips the check of the certificate and the host name. The connection stays
                encrypted. Use it only for a mail server that you trust.
              </p>
            </div>
          )}
          <Separator />
          <div className="space-y-2">
            <Label>
              Recipient Emails (comma-separated)
              <OverrideMarker path={["notifications", "email_notifications", "emails"]} />
            </Label>
            <Input
              aria-label="Recipient Emails (comma-separated)"
              value={Array.isArray(email.emails) ? (email.emails as string[]).join(", ") : ""}
              onChange={(e) =>
                setNotificationsPath(["email_notifications", "emails"], csvToArray(e.target.value))
              }
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>
              Gotify
              <OverrideMarker path={["notifications", "gotify", "enabled"]} />
            </CardTitle>
            <div className="flex items-center gap-2">
              <TestButton integration="gotify" getConfig={() => gotify} />
              <Switch
                aria-label="Gotify"
                checked={Boolean(gotify.enabled)}
                onCheckedChange={(v) => setNotificationsPath(["gotify", "enabled"], v)}
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>
                URL
                <OverrideMarker path={["notifications", "gotify", "url"]} />
              </Label>
              <NullableInput
                value={gotify.url as string | null}
                onValueChange={(v) => setNotificationsPath(["gotify", "url"], v)}
                type="url"
                placeholder="https://gotify.example.com"
              />
            </div>
            <div className="space-y-2">
              <Label>
                API Key
                <OverrideMarker path={["notifications", "gotify", "api_key"]} />
              </Label>
              <SecretInput
                aria-label="API Key"
                value={String(gotify.api_key ?? "")}
                onValueChange={(v) => setNotificationsPath(["gotify", "api_key"], v)}
              />
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>
              ntfy
              <OverrideMarker path={["notifications", "ntfy", "enabled"]} />
            </CardTitle>
            <div className="flex items-center gap-2">
              <TestButton integration="ntfy" getConfig={() => ntfy} />
              <Switch
                aria-label="ntfy"
                checked={Boolean(ntfy.enabled)}
                onCheckedChange={(v) => setNotificationsPath(["ntfy", "enabled"], v)}
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <Label>
              URL
              <OverrideMarker path={["notifications", "ntfy", "url"]} />
            </Label>
            <SecretInput
              aria-label="URL"
              value={ntfy.url as string | null}
              onValueChange={(v) => setNotificationsPath(["ntfy", "url"], v || null)}
              placeholder="https://ntfy.sh/your-topic"
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>
              Pushover
              <OverrideMarker path={["notifications", "pushover", "enabled"]} />
            </CardTitle>
            <div className="flex items-center gap-2">
              <TestButton integration="pushover" getConfig={() => pushover} />
              <Switch
                aria-label="Pushover"
                checked={Boolean(pushover.enabled)}
                onCheckedChange={(v) => setNotificationsPath(["pushover", "enabled"], v)}
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>
                API Key
                <OverrideMarker path={["notifications", "pushover", "api_key"]} />
              </Label>
              <SecretInput
                aria-label="API Key"
                value={String(pushover.api_key ?? "")}
                onValueChange={(v) => setNotificationsPath(["pushover", "api_key"], v)}
              />
            </div>
            <div className="space-y-2">
              <Label>
                User Key
                <OverrideMarker path={["notifications", "pushover", "user"]} />
              </Label>
              <SecretInput
                aria-label="User Key"
                value={String(pushover.user ?? "")}
                onValueChange={(v) => setNotificationsPath(["pushover", "user"], v)}
              />
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <div>
              <CardTitle>
                Webhook
                <OverrideMarker path={["notifications", "webhook", "enabled"]} />
              </CardTitle>
              <CardDescription>
                Sends each notification as a JSON request to a URL that you select.
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              <TestButton integration="webhook" getConfig={() => webhook} />
              <Switch
                aria-label="Send notifications to the webhook"
                checked={Boolean(webhook.enabled)}
                onCheckedChange={(v) => setNotificationsPath(["webhook", "enabled"], v)}
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="webhook-url">
                URL
                <OverrideMarker path={["notifications", "webhook", "url"]} />
              </Label>
              <SecretInput
                id="webhook-url"
                value={webhook.url as string | null}
                onValueChange={(v) => setNotificationsPath(["webhook", "url"], v || null)}
                placeholder="https://hooks.example.com/miramedia"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="webhook-secret">
                Signing secret
                <OverrideMarker path={["notifications", "webhook", "signing_secret"]} />
              </Label>
              <SecretInput
                id="webhook-secret"
                value={String(webhook.signing_secret ?? "")}
                onValueChange={(v) => setNotificationsPath(["webhook", "signing_secret"], v)}
              />
              <p className="text-xs text-muted-foreground">
                Optional. MiraMedia signs each request with it, so that the receiver can check the
                sender.
              </p>
            </div>
          </div>
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <Switch
                id="webhook-private"
                checked={Boolean(webhook.allow_private_network)}
                onCheckedChange={(v) =>
                  setNotificationsPath(["webhook", "allow_private_network"], v)
                }
              />
              <Label htmlFor="webhook-private">
                Allow an address in the local network{" "}
                <OverrideMarker path={["notifications", "webhook", "allow_private_network"]} />
              </Label>
            </div>
            <div className="flex items-center gap-2">
              <Switch
                id="webhook-insecure"
                checked={Boolean(webhook.allow_insecure_transport)}
                onCheckedChange={(v) =>
                  setNotificationsPath(["webhook", "allow_insecure_transport"], v)
                }
              />
              <Label htmlFor="webhook-insecure">
                Allow http{" "}
                <OverrideMarker path={["notifications", "webhook", "allow_insecure_transport"]} />
              </Label>
            </div>
            <p className="text-xs text-muted-foreground">
              With http, other devices on the network can read the message and its signature.
            </p>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
