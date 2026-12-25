"use client";

import * as React from "react";
import Link from "next/link";
import { AlertCircle } from "lucide-react";
import { toast } from "sonner";
import { OauthButton } from "@/components/auth/oauth-button";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Spinner } from "@/components/ui/spinner";
import { useQueryClient } from "@tanstack/react-query";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { ApiError } from "@/lib/api/fetch";
import { authCookieLogin } from "@/lib/api/gen/endpoints/auth/auth";
import { beginAuthTransition, hardNavigate, returnPath } from "@/lib/auth";
import { cn } from "@/lib/utils";

type Props = {
  oauthProviderNames: string[];
  allowRegistration?: boolean;
  /** False when the server accepts only OpenID Connect sign-in. */
  passwordLogin?: boolean;
  /** False when the server sends no password reset emails. */
  passwordReset?: boolean;
};

export function LoginCard({
  oauthProviderNames,
  allowRegistration = false,
  passwordLogin = true,
  passwordReset = false,
}: Props) {
  const qc = useQueryClient();
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [needsCode, setNeedsCode] = React.useState(false);
  const [code, setCode] = React.useState("");
  const [errorMessage, setErrorMessage] = React.useState("");
  const [successMessage, setSuccessMessage] = React.useState("");
  const [isLoading, setIsLoading] = React.useState(false);

  async function handleLogin(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIsLoading(true);
    setErrorMessage("");
    setSuccessMessage("");

    try {
      // Transition BEFORE authenticating, not just before navigating: this
      // advances the auth generation and drains any in-flight 401 exit, so a
      // response still travelling for the previous session cannot land on — or
      // log out — the session this POST is about to establish.
      await beginAuthTransition(qc);

      let failure: ApiError | undefined;
      try {
        await authCookieLogin({ username: email, password, scope: "", code });
      } catch (err) {
        if (!(err instanceof ApiError)) throw err;
        failure = err;
      }

      if (failure?.detail === "LOGIN_SECOND_FACTOR_REQUIRED") {
        setNeedsCode(true);
      } else if (failure === undefined) {
        const message = "Login successful! Redirecting...";
        setSuccessMessage(message);
        toast.success(message);
        // Full document load: no QueryObserver from the previous session can
        // survive into the new one.
        const next = new URLSearchParams(window.location.search).get("next");
        hardNavigate(returnPath(next) ?? "/dashboard");
      } else {
        toast.error("Login failed!");
        setCode("");
        setErrorMessage(
          failure.status === 429 || failure.detail === "LOGIN_SECOND_FACTOR_INVALID"
            ? apiErrorDetail(failure, "Too many attempts. Try again later.")
            : "Login failed! Please check your credentials and try again.",
        );
      }
    } catch (err) {
      console.error("Login request threw:", err);
      const detail = err instanceof Error ? err.message : String(err);
      toast.error("Unable to reach server.");
      setErrorMessage(`Unable to reach server: ${detail}`);
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <>
      {/* w-full: parent is a flex column, and mx-auto cancels cross-axis stretch,
          so without it the card shrinks to fit-content and only reaches max-w-sm
          once an error alert widens the content. */}
      <Card className="mx-auto w-full max-w-sm">
        <CardHeader>
          <CardTitle className="text-2xl">Login</CardTitle>
          <CardDescription>
            {passwordLogin
              ? "Enter your email below to log in to your account"
              : "Log in with your account provider"}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {passwordLogin && (
            <form className="grid gap-4" onSubmit={handleLogin}>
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
                <div className="flex items-center">
                  <Label htmlFor="password">Password</Label>
                  {passwordReset && (
                    <Link
                      className="ml-auto inline-block text-sm underline"
                      href="/login/forgot-password"
                      tabIndex={-1}
                    >
                      Forgot your password?
                    </Link>
                  )}
                </div>
                <Input
                  id="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    setNeedsCode(false);
                    setCode("");
                  }}
                  required
                />
              </div>
              {needsCode && (
                <div className="grid gap-2">
                  <Label htmlFor="code">Code from your authenticator app</Label>
                  <Input
                    id="code"
                    autoComplete="one-time-code"
                    autoCapitalize="none"
                    spellCheck={false}
                    maxLength={32}
                    aria-describedby="code-help"
                    autoFocus
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    required
                  />
                  <p id="code-help" className="text-xs text-muted-foreground">
                    You can also use a recovery code.
                  </p>
                </div>
              )}

              {errorMessage && (
                <Alert variant="destructive">
                  <AlertCircle className="size-4" />
                  <AlertTitle>Error</AlertTitle>
                  <AlertDescription>{errorMessage}</AlertDescription>
                </Alert>
              )}

              <Button className="w-full" disabled={isLoading} type="submit">
                {isLoading && <Spinner className="mr-2" />}
                Login
              </Button>
            </form>
          )}
          {oauthProviderNames.map((name) => (
            <React.Fragment key={name}>
              {passwordLogin && (
                <div className="relative mt-2 text-center text-sm after:absolute after:inset-0 after:top-1/2 after:z-0 after:flex after:items-center after:border-t after:border-border">
                  <span className="relative z-10 bg-background px-2 text-muted-foreground">
                    Or continue with
                  </span>
                </div>
              )}
              <OauthButton name={name} />
            </React.Fragment>
          ))}
          {allowRegistration && passwordLogin && (
            <div className="mt-4 text-center text-sm">
              {/* Plain Link (not Button+render) so assistive tech exposes a real link. */}
              <Link href="/login/signup" className={cn(buttonVariants({ variant: "link" }))}>
                Don&apos;t have an account? Sign up
              </Link>
            </div>
          )}
        </CardContent>
      </Card>

      {successMessage && (
        <div className="relative">
          <div className="absolute right-0 left-0 mx-auto mt-4 max-w-sm space-y-2">
            <Alert variant="default">
              <AlertTitle>Success</AlertTitle>
              <AlertDescription>{successMessage}</AlertDescription>
            </Alert>
          </div>
        </div>
      )}
    </>
  );
}
