"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy } from "lucide-react";
import { toast } from "sonner";
import { encode } from "uqr";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { StatusPill } from "@/components/ui/status-pill";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { getAuthMetadata } from "@/lib/api/gen/endpoints/openid/openid";
import {
  confirmMySecondFactor,
  disableMySecondFactor,
  getMySecondFactor,
  replaceMyRecoveryCodes,
  startMySecondFactor,
} from "@/lib/api/gen/endpoints/users/users";
import type { SecondFactorSetup } from "@/lib/api/gen/models";

const QUERY_KEY = ["users", "me", "second-factor"];

type Step =
  | { name: "none" }
  | { name: "start" }
  | { name: "confirm"; setup: SecondFactorSetup }
  | { name: "codes"; codes: string[] }
  | { name: "change"; action: "disable" | "recovery" };

export function TwoFactorCard() {
  const qc = useQueryClient();
  const [step, setStep] = React.useState<Step>({ name: "none" });
  const status = useQuery({
    queryKey: QUERY_KEY,
    queryFn: ({ signal }) => getMySecondFactor({ signal }),
  });
  const metadata = useQuery({
    queryKey: ["auth", "metadata"],
    queryFn: ({ signal }) => getAuthMetadata({ signal }),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: QUERY_KEY });
  const close = () => setStep({ name: "none" });
  const showCodes = (codes: string[]) => {
    setStep({ name: "codes", codes });
    void refresh();
  };

  // Without a password login, the account provider has its own second factor.
  if (metadata.data?.password_login === false && !status.data?.enabled) return null;
  const enabled = status.data?.enabled;

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div className="space-y-1.5">
          <CardTitle>Two-factor authentication</CardTitle>
          <CardDescription>
            The login with your password also asks for a code from an authenticator app.
          </CardDescription>
        </div>
        {status.data && (
          <StatusPill status={enabled ? "enabled" : "disabled"} label={enabled ? "On" : "Off"} />
        )}
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {status.isError && !status.data && (
          <div className="flex items-center gap-2 text-destructive" role="alert">
            Failed to load the state of two-factor authentication.
            <Button
              variant="outline"
              size="sm"
              disabled={status.isFetching}
              onClick={() => void status.refetch()}
            >
              Retry
            </Button>
          </div>
        )}
        {step.name === "none" && status.data && !enabled && (
          <Button size="sm" onClick={() => setStep({ name: "start" })}>
            Set up
          </Button>
        )}
        {step.name === "none" && status.data?.enabled && (
          <>
            <p className={status.data.recovery_codes_left < 3 ? "text-warning" : undefined}>
              Recovery codes left: {status.data.recovery_codes_left}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setStep({ name: "change", action: "recovery" })}
              >
                New recovery codes
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setStep({ name: "change", action: "disable" })}
              >
                Turn off
              </Button>
            </div>
          </>
        )}
        {step.name === "start" && (
          <PasswordStep onCancel={close} onDone={(setup) => setStep({ name: "confirm", setup })} />
        )}
        {step.name === "confirm" && (
          <ConfirmStep setup={step.setup} onCancel={close} onDone={showCodes} />
        )}
        {step.name === "change" && (
          <ChangeStep
            action={step.action}
            onCancel={close}
            onCodes={showCodes}
            onDisabled={() => {
              toast.success("Two-factor authentication is off.");
              close();
              void refresh();
            }}
          />
        )}
        {step.name === "codes" && <RecoveryCodesStep codes={step.codes} onDone={close} />}
      </CardContent>
    </Card>
  );
}

function StepForm({
  submit,
  disabled,
  pending,
  onSubmit,
  onCancel,
  children,
}: {
  submit: string;
  disabled: boolean;
  pending: boolean;
  onSubmit: () => void;
  onCancel: () => void;
  children: React.ReactNode;
}) {
  return (
    <form
      className="max-w-md space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (!disabled && !pending) onSubmit();
      }}
    >
      {children}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={disabled || pending}>
          {submit}
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function PasswordInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const id = React.useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>Current password</Label>
      <Input
        id={id}
        type="password"
        autoComplete="current-password"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  );
}

function CodeInput({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const id = React.useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        autoComplete="one-time-code"
        autoCapitalize="none"
        spellCheck={false}
        maxLength={32}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  );
}

const onError = (error: unknown) =>
  toast.error(apiErrorDetail(error, "The change could not be saved."));

function PasswordStep({
  onCancel,
  onDone,
}: {
  onCancel: () => void;
  onDone: (setup: SecondFactorSetup) => void;
}) {
  const [password, setPassword] = React.useState("");
  const start = useMutation({
    mutationFn: () => startMySecondFactor({ current_password: password }),
    onSuccess: onDone,
    onError,
  });
  return (
    <StepForm
      submit="Continue"
      disabled={password === ""}
      pending={start.isPending}
      onSubmit={() => start.mutate()}
      onCancel={onCancel}
    >
      <PasswordInput value={password} onChange={setPassword} />
    </StepForm>
  );
}

function ConfirmStep({
  setup,
  onCancel,
  onDone,
}: {
  setup: SecondFactorSetup;
  onCancel: () => void;
  onDone: (codes: string[]) => void;
}) {
  const [code, setCode] = React.useState("");
  const confirm = useMutation({
    mutationFn: () => confirmMySecondFactor({ code }),
    onSuccess: ({ recovery_codes }) => onDone(recovery_codes),
    onError,
  });
  return (
    <StepForm
      submit="Turn on"
      disabled={code.trim() === ""}
      pending={confirm.isPending}
      onSubmit={() => confirm.mutate()}
      onCancel={onCancel}
    >
      <p>Scan the QR code with your authenticator app, or type the setup key in the app.</p>
      <QrCode text={setup.uri} />
      <div>
        <p className="text-muted-foreground">Setup key</p>
        <p className="font-mono break-all">{setup.secret.match(/.{1,4}/g)?.join(" ")}</p>
      </div>
      <CodeInput label="Code from the app" value={code} onChange={setCode} />
    </StepForm>
  );
}

function ChangeStep({
  action,
  onCancel,
  onCodes,
  onDisabled,
}: {
  action: "disable" | "recovery";
  onCancel: () => void;
  onCodes: (codes: string[]) => void;
  onDisabled: () => void;
}) {
  const [password, setPassword] = React.useState("");
  const [code, setCode] = React.useState("");
  const change = useMutation({
    mutationFn: async () => {
      const body = { current_password: password, code };
      if (action === "recovery") return (await replaceMyRecoveryCodes(body)).recovery_codes;
      await disableMySecondFactor(body);
      return null;
    },
    onSuccess: (codes) => (codes ? onCodes(codes) : onDisabled()),
    onError,
  });
  return (
    <StepForm
      submit={action === "recovery" ? "Make new codes" : "Turn off"}
      disabled={password === "" || code.trim() === ""}
      pending={change.isPending}
      onSubmit={() => change.mutate()}
      onCancel={onCancel}
    >
      {action === "recovery" && <p>The old recovery codes stop when you make new codes.</p>}
      <PasswordInput value={password} onChange={setPassword} />
      <CodeInput label="Code from the app, or a recovery code" value={code} onChange={setCode} />
    </StepForm>
  );
}

function RecoveryCodesStep({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  return (
    <div className="max-w-md space-y-4">
      <p role="status">
        Two-factor authentication is on. Keep these recovery codes in a safe place. Each code works
        one time, when you do not have the app. MiraMedia does not show them again.
      </p>
      <ul aria-label="Recovery codes" className="grid grid-cols-2 gap-2 font-mono">
        {codes.map((code) => (
          <li key={code}>{code}</li>
        ))}
      </ul>
      <div className="flex gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(codes.join("\n"));
              toast.success("Copied.");
            } catch {
              // The browser has no clipboard on a page without HTTPS.
              toast.error("The browser could not copy the codes. Select them by hand.");
            }
          }}
        >
          <Copy className="h-4 w-4" />
          Copy
        </Button>
        <Button size="sm" onClick={onDone}>
          I saved the codes
        </Button>
      </div>
    </div>
  );
}

function QrCode({ text }: { text: string }) {
  const { data, size } = React.useMemo(() => encode(text, { border: 4 }), [text]);
  const path = data
    .flatMap((row, y) => row.map((dark, x) => (dark ? `M${x} ${y}h1v1h-1z` : "")))
    .join("");
  // The colors are fixed: many apps cannot read a light code on a dark background.
  return (
    <svg
      role="img"
      aria-label="QR code for the authenticator app"
      viewBox={`0 0 ${size} ${size}`}
      shapeRendering="crispEdges"
      className="size-48 rounded-md bg-white"
    >
      <path d={path} fill="black" />
    </svg>
  );
}
