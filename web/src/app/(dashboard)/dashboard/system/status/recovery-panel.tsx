"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { Copy, Download } from "lucide-react";
import { toast } from "sonner";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { StatusPill, type StatusTone } from "@/components/ui/status-pill";
import { getDiagnosticsRecovery } from "@/lib/api/gen/endpoints/diagnostics/diagnostics";
import type { RecoveryComponent, RecoveryReport } from "@/lib/api/gen/models";
import { saveBlob } from "@/lib/download-file";
import { STATUS_ERROR_MESSAGE } from "@/lib/status";

const NEED: Record<RecoveryComponent["need"], { label: string; tone: StatusTone }> = {
  required: { label: "Necessary", tone: "default" },
  own_backup: { label: "Your own backup", tone: "destructive" },
  optional: { label: "Optional", tone: "secondary" },
};

type Step = { title: string; command: string };

// The same commands are in the guide "Backup and restore", and
// tests/integration/test_recovery_roundtrip.py runs the two of PostgreSQL.
const BACK_UP: Step[] = [
  { title: "Stop MiraMedia. The database continues.", command: "docker compose stop api" },
  {
    title: "Write the database to a file",
    command:
      'mkdir -p backup\ndocker compose exec -T db sh -c \'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc\' > backup/miramedia.dump',
  },
  {
    title: "Copy the configuration and the Compose file",
    command: "cp -R config docker-compose.yaml backup/",
  },
  {
    title: "Write the checksums",
    command: "(cd backup && sha256sum miramedia.dump config/config.toml > sha256sums)",
  },
  { title: "Start MiraMedia", command: "docker compose start api" },
];
const RESTORE: Step[] = [
  {
    title: "Examine the files of the backup",
    command: "(cd backup && sha256sum -c sha256sums)",
  },
  {
    title: "Stop everything, and keep the old database folder",
    command: "docker compose down\nmv postgres postgres-old",
  },
  { title: "Start an empty database", command: "docker compose up -d --wait db" },
  {
    title: "Restore the database",
    command:
      'docker compose exec -T db sh -c \'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction\' < backup/miramedia.dump',
  },
  {
    title: "Put the configuration back and start MiraMedia",
    command: "cp -R backup/config .\ndocker compose up -d",
  },
];

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast.success("Copied.");
  } catch {
    // The browser has no clipboard on a page without HTTPS.
    toast.error("The browser could not copy the text. Select it by hand.");
  }
}

export function StatusRecoveryPanel({ enabled }: { enabled: boolean }) {
  const query = useQuery({
    queryKey: ["diagnostics", "recovery"],
    queryFn: ({ signal }) => getDiagnosticsRecovery({ signal }),
    enabled,
  });
  const report = query.data;

  return (
    <>
      <Alert>
        <AlertTitle>MiraMedia makes no backup</AlertTitle>
        <AlertDescription>
          It tells you what to copy and gives you the commands. The database file does not contain
          your shows and movies. Make a backup of these folders with your own tool.
        </AlertDescription>
      </Alert>
      <Card>
        <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1.5">
            <CardTitle>Recovery report</CardTitle>
            <CardDescription>
              It contains no secret values. Keep it together with your backup.
            </CardDescription>
          </div>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={!report}
              onClick={() => void copy(JSON.stringify(report, null, 2))}
            >
              <Copy className="h-4 w-4" />
              Copy
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={!report}
              onClick={() =>
                saveBlob(
                  new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }),
                  "miramedia-recovery-report.json",
                )
              }
            >
              <Download className="h-4 w-4" />
              Download
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          {query.isPending && <p>Loading…</p>}
          {query.isError && !report && (
            <div className="flex items-center gap-2 text-destructive" role="alert">
              {STATUS_ERROR_MESSAGE}
              <Button
                variant="outline"
                size="sm"
                disabled={query.isFetching}
                onClick={() => void query.refetch()}
              >
                Retry
              </Button>
            </div>
          )}
          {report && <Report report={report} />}
        </CardContent>
      </Card>
      <StepsCard
        title="Back up"
        description="Run these commands in the folder with your docker-compose.yaml file."
        steps={BACK_UP}
      />
      <StepsCard
        title="Restore"
        description="Use the same version of MiraMedia as the backup, or a newer one."
        steps={RESTORE}
      />
    </>
  );
}

function Report({ report }: { report: RecoveryReport }) {
  return (
    <>
      <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-[auto_1fr]">
        <dt className="text-muted-foreground">Version</dt>
        <dd>{report.app_version}</dd>
        <dt className="text-muted-foreground">Database revision</dt>
        <dd className="font-mono">{report.database_revision ?? "Unknown"}</dd>
        <dt className="text-muted-foreground">Secrets in use</dt>
        <dd className="break-words">{report.secrets.join(", ") || "None"}</dd>
      </dl>
      <ul aria-label="Parts of a backup" className="divide-y rounded-lg border">
        {report.components.map(({ name, path, need }) => (
          <li key={name} className="flex items-center justify-between gap-4 px-4 py-3">
            <div className="min-w-0">
              <p className="font-medium">{name}</p>
              <p className="font-mono text-xs break-all text-muted-foreground">{path}</p>
            </div>
            <StatusPill status={need} variant={NEED[need].tone} label={NEED[need].label} />
          </li>
        ))}
      </ul>
    </>
  );
}

function StepsCard({
  title,
  description,
  steps,
}: {
  title: string;
  description: string;
  steps: Step[];
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <ol className="space-y-4 text-sm">
          {steps.map((step, index) => (
            <li key={step.title} className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <p className="font-medium">
                  {index + 1}. {step.title}
                </p>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={`Copy the command: ${step.title}`}
                  onClick={() => void copy(step.command)}
                >
                  <Copy className="h-4 w-4" />
                </Button>
              </div>
              <pre className="rounded-md bg-muted p-3 font-mono text-xs break-all whitespace-pre-wrap">
                {step.command}
              </pre>
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}
