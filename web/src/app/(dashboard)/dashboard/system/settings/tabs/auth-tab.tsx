"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { SecretInput } from "@/components/ui/secret-input";
import { TestButton } from "@/components/ui/test-button";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import { csvToArray, type AnyObj, type SetPath } from "../_shared";

function listText(value: unknown): string {
  return Array.isArray(value) ? (value as string[]).join(", ") : "";
}

export function AuthTab({ auth, setAuthPath }: { auth: AnyObj; setAuthPath: SetPath }) {
  const au = auth;
  const oidc = (au.openid_connect as AnyObj | undefined) ?? {};
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Authentication Settings</CardTitle>
          <CardDescription>Session and password reset configuration</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Session Lifetime (seconds)"
              path={["auth", "session_lifetime"]}
              section={auth}
              set={setAuthPath}
              min={1}
            />
          </div>
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <Label>
              Email Password Resets
              <OverrideMarker path={["auth", "email_password_resets"]} />
            </Label>
            <Switch
              aria-label="Email Password Resets"
              checked={Boolean(au.email_password_resets)}
              onCheckedChange={(v) => setAuthPath(["email_password_resets"], v)}
            />
          </div>
          <div className="flex items-center justify-between gap-4 rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label htmlFor="allow-registration">
                Open Registration
                <OverrideMarker path={["auth", "allow_registration"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Show Sign up on the login page. Each new account waits until an administrator
                activates it.
              </p>
            </div>
            <Switch
              id="allow-registration"
              checked={Boolean(au.allow_registration)}
              onCheckedChange={(v) => setAuthPath(["allow_registration"], v)}
            />
          </div>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>OpenID Connect</CardTitle>
          <CardDescription>Single sign-on via OpenID Connect provider</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center gap-2">
            <Switch
              aria-label="OpenID Connect"
              checked={Boolean(oidc.enabled)}
              onCheckedChange={(v) => setAuthPath(["openid_connect", "enabled"], v)}
            />
            <Label>
              Enabled <OverrideMarker path={["auth", "openid_connect", "enabled"]} />
            </Label>
            <div className="ml-auto">
              <TestButton integration="oidc" getConfig={() => oidc} />
            </div>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>
                Provider Name
                <OverrideMarker path={["auth", "openid_connect", "name"]} />
              </Label>
              <Input
                aria-label="Provider Name"
                value={String(oidc.name ?? "")}
                onChange={(e) => setAuthPath(["openid_connect", "name"], e.target.value)}
                placeholder="OAuth2"
              />
            </div>
            <div className="space-y-2">
              <Label>
                Client ID
                <OverrideMarker path={["auth", "openid_connect", "client_id"]} />
              </Label>
              <Input
                aria-label="Client ID"
                value={String(oidc.client_id ?? "")}
                onChange={(e) => setAuthPath(["openid_connect", "client_id"], e.target.value)}
              />
            </div>
            <div className="space-y-2">
              <Label>
                Client Secret
                <OverrideMarker path={["auth", "openid_connect", "client_secret"]} />
              </Label>
              <SecretInput
                aria-label="Client Secret"
                value={String(oidc.client_secret ?? "")}
                onValueChange={(v) => setAuthPath(["openid_connect", "client_secret"], v)}
              />
            </div>
            <div className="space-y-2">
              <Label>
                Configuration Endpoint
                <OverrideMarker path={["auth", "openid_connect", "configuration_endpoint"]} />
              </Label>
              <Input
                aria-label="Configuration Endpoint"
                value={String(oidc.configuration_endpoint ?? "")}
                onChange={(e) =>
                  setAuthPath(["openid_connect", "configuration_endpoint"], e.target.value)
                }
                placeholder="https://example.com/.well-known/openid-configuration"
              />
            </div>
            <div className="space-y-2">
              <Label>
                Extra Scopes (comma-separated)
                <OverrideMarker path={["auth", "openid_connect", "extra_scopes"]} />
              </Label>
              <Input
                aria-label="Extra Scopes (comma-separated)"
                value={listText(oidc.extra_scopes)}
                onChange={(e) =>
                  setAuthPath(["openid_connect", "extra_scopes"], csvToArray(e.target.value))
                }
                placeholder="groups"
              />
              <p className="text-xs text-muted-foreground">
                Requested in addition to openid, email and profile.
              </p>
            </div>
            <div className="space-y-2">
              <Label>
                Groups Claim
                <OverrideMarker path={["auth", "openid_connect", "groups_claim"]} />
              </Label>
              <Input
                aria-label="Groups Claim"
                value={String(oidc.groups_claim ?? "")}
                onChange={(e) => setAuthPath(["openid_connect", "groups_claim"], e.target.value)}
                placeholder="groups"
              />
            </div>
            <div className="space-y-2 md:col-span-2">
              <Label>
                Admin Groups (comma-separated)
                <OverrideMarker path={["auth", "openid_connect", "admin_groups"]} />
              </Label>
              <Input
                aria-label="Admin Groups (comma-separated)"
                value={listText(oidc.admin_groups)}
                onChange={(e) =>
                  setAuthPath(["openid_connect", "admin_groups"], csvToArray(e.target.value))
                }
                placeholder="miramedia-admins"
              />
              <p className="text-xs text-muted-foreground">
                Members become superusers when they log in with OpenID Connect; other OIDC users
                lose superuser. Leave empty to manage roles in System → Users only.
              </p>
            </div>
          </div>
          <div className="flex items-center justify-between gap-4 rounded-md border px-4 py-3">
            <div className="space-y-1">
              <Label>
                Disable Password Login
                <OverrideMarker path={["auth", "openid_connect", "disable_password_login"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Only OpenID Connect sign-in while the provider is active. If the provider fails to
                load, password login comes back.
              </p>
            </div>
            <Switch
              aria-label="Disable Password Login"
              checked={Boolean(oidc.disable_password_login)}
              onCheckedChange={(v) => setAuthPath(["openid_connect", "disable_password_login"], v)}
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
