"use client";

import * as React from "react";
import Link from "next/link";
import { AlertCircle } from "lucide-react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import { OauthButton } from "@/components/auth/oauth-button";
import { LoadingBar } from "@/components/loading-bar";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { markSetupComplete } from "@/hooks/use-setup-gate";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { ApiError } from "@/lib/api/fetch";
import { setupCreateAdmin } from "@/lib/api/gen/endpoints/auth/auth";

/** The reason of a 400 `{ detail: { code, reason } }`: the server refused the password. */
function passwordReason(error: ApiError): string | undefined {
  const { detail } = error;
  if (typeof detail !== "object" || detail === null || !("reason" in detail)) return undefined;
  return typeof detail.reason === "string" ? detail.reason : undefined;
}

export function SetupCard({ oauthProviderNames }: { oauthProviderNames: string[] }) {
  const qc = useQueryClient();
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [confirmPassword, setConfirmPassword] = React.useState("");
  const [passwordError, setPasswordError] = React.useState("");
  const [errorMessage, setErrorMessage] = React.useState("");
  const [isLoading, setIsLoading] = React.useState(false);

  const mismatch = confirmPassword !== "" && password !== confirmPassword;

  function showFailure(err: unknown) {
    if (!(err instanceof ApiError)) {
      setErrorMessage("Unable to reach server. Please try again.");
      return;
    }
    if (err.status === 409) {
      toast.info("The administrator account already exists. Please log in.");
      markSetupComplete(qc);
      return;
    }
    const reason = passwordReason(err);
    if (reason) setPasswordError(reason);
    else if (err.status === 422) setErrorMessage("Enter a valid email address.");
    else setErrorMessage(apiErrorDetail(err, "Could not create the administrator account."));
  }

  async function handleSetup(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIsLoading(true);
    setPasswordError("");
    setErrorMessage("");
    try {
      await setupCreateAdmin({ email, password });
      toast.success("Administrator account created! You can now log in.");
      markSetupComplete(qc);
    } catch (err) {
      showFailure(err);
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <Card className="mx-auto max-w-sm">
      <CardHeader>
        <CardTitle className="text-2xl">Set up MiraMedia</CardTitle>
        <CardDescription>
          No account exists yet. Create the administrator account of this install.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="grid gap-4" onSubmit={handleSetup}>
          <div className="grid gap-2">
            <Label htmlFor="email">Email</Label>
            <Input
              id="email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="m@example.com"
              required
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                setPasswordError("");
              }}
              aria-invalid={passwordError !== ""}
              aria-describedby="password-hint"
              required
            />
            {passwordError ? (
              <p id="password-hint" role="alert" className="text-sm text-destructive">
                {passwordError}
              </p>
            ) : (
              <p id="password-hint" className="text-sm text-muted-foreground">
                Use at least 8 characters.
              </p>
            )}
          </div>
          <div className="grid gap-2">
            <Label htmlFor="confirm-password">Confirm Password</Label>
            <Input
              id="confirm-password"
              type="password"
              autoComplete="new-password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              aria-invalid={mismatch}
              aria-describedby={mismatch ? "confirm-password-error" : undefined}
              required
            />
            {mismatch && (
              <p id="confirm-password-error" className="text-sm text-destructive">
                Passwords do not match.
              </p>
            )}
          </div>
          {errorMessage && (
            <Alert variant="destructive">
              <AlertCircle className="size-4" />
              <AlertTitle>Error</AlertTitle>
              <AlertDescription>{errorMessage}</AlertDescription>
            </Alert>
          )}
          {isLoading && <LoadingBar />}
          <Button
            className="w-full"
            disabled={isLoading || password === "" || password !== confirmPassword}
            type="submit"
          >
            Create administrator
          </Button>
        </form>
        {oauthProviderNames.length > 0 && (
          <>
            <div className="relative mt-2 text-center text-sm after:absolute after:inset-0 after:top-1/2 after:z-0 after:flex after:items-center after:border-t after:border-border">
              <span className="relative z-10 bg-background px-2 text-muted-foreground">
                Or continue with
              </span>
            </div>
            {oauthProviderNames.map((name) => (
              <OauthButton key={name} name={name} />
            ))}
            <p className="mt-4 text-center text-sm text-muted-foreground">
              A member of an administrator group can sign in with the provider.
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** Setup of an install that accepts only provider sign-in: there is no password to create. */
export function ProviderSetupCard({ oauthProviderNames }: { oauthProviderNames: string[] }) {
  return (
    <Card className="mx-auto max-w-sm">
      <CardHeader>
        <CardTitle className="text-2xl">Set up MiraMedia</CardTitle>
        <CardDescription>
          No account exists yet. This install uses provider sign-in. The first member of an
          administrator group who logs in becomes the administrator.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {oauthProviderNames.map((name) => (
          <OauthButton key={name} name={name} />
        ))}
        <div className="mt-4 text-center text-sm">
          <Link className="underline" href="/docs/configuration/authentication">
            Read the authentication guide
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}
