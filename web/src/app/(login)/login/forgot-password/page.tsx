"use client";

import * as React from "react";
import Link from "next/link";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { resetForgotPassword } from "@/lib/api/gen/endpoints/auth/auth";

export default function ForgotPasswordPage() {
  const [email, setEmail] = React.useState("");
  const [isLoading, setIsLoading] = React.useState(false);
  const [isSuccess, setIsSuccess] = React.useState(false);
  const inFlight = React.useRef(false);

  async function requestPasswordReset() {
    if (inFlight.current) return;
    if (!email) {
      toast.error("Please enter your email address.");
      return;
    }
    inFlight.current = true;
    setIsLoading(true);
    try {
      await resetForgotPassword({ email });
      setIsSuccess(true);
      toast.success(
        "If password reset emails are enabled on this server, check your inbox for instructions.",
      );
    } catch {
      // An HTTP failure and a rejected transport (which may carry request
      // context) both show only the generic notice.
      toast.error("Failed to send reset email");
    } finally {
      inFlight.current = false;
      setIsLoading(false);
    }
  }

  return (
    <Card className="mx-auto max-w-sm">
      <CardHeader>
        <CardTitle className="text-2xl">Forgot Password</CardTitle>
        <CardDescription>
          {isSuccess
            ? "If password reset emails are enabled and SMTP is configured, check your inbox for instructions. Otherwise, contact an administrator."
            : "Enter your email address and we'll send you a link to reset your password."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {isSuccess ? (
          <div className="space-y-4">
            <div className="rounded-lg bg-green-50 p-4 text-center dark:bg-green-950">
              <p className="text-sm text-green-700 dark:text-green-300">
                Password reset request received.
              </p>
            </div>
            <div className="text-center text-sm text-muted-foreground">
              <p>Didn&apos;t receive the email? Check your spam folder or</p>
              <button
                type="button"
                className="text-primary hover:underline"
                onClick={() => {
                  setIsSuccess(false);
                  setEmail("");
                }}
              >
                try again
              </button>
            </div>
          </div>
        ) : (
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              requestPasswordReset();
            }}
          >
            <div className="grid gap-2">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                type="email"
                placeholder="m@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={isLoading}
                required
              />
            </div>
            <Button type="submit" className="w-full" disabled={isLoading || !email}>
              {isLoading ? "Sending Reset Email..." : "Send Reset Email"}
            </Button>
          </form>
        )}
        <div className="mt-4 text-center text-sm">
          <Link className="font-semibold text-primary hover:underline" href="/login">
            Back to Login
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}
