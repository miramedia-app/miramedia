"use client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ApiError } from "@/lib/api/fetch";
import {
  cancelEncodeJob,
  getEncodeStatus,
  listEncodeJobs,
  pauseEncodeQueue,
  resumeEncodeQueue,
  retryEncodeJob,
  scanEncodeLibrary,
} from "@/lib/api/gen/endpoints/encode/encode";
import { bulkMutate } from "@/lib/bulk-mutate";
import { loadEncodePage, type EncodeJob, type EncodeQueueTab } from "@/lib/encode-queue";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { qk } from "@/lib/query-keys";
import { useEventStream } from "./use-event-stream";
export function useEncodeQueue(tab: EncodeQueueTab, page: number, pageSize: number) {
  const qc = useQueryClient();
  const status = useQuery({
    queryKey: qk.encode.status(),
    queryFn: async ({ signal }) => {
      try {
        return await getEncodeStatus({ signal });
      } catch (err) {
        if (err instanceof ApiError) throw new Error("Failed to load encode status");
        throw err;
      }
    },
    refetchInterval: (query) => (query.state.data?.running ? 5000 : 60000),
  });
  const jobs = useQuery({
    queryKey: qk.encode.list(tab, page, pageSize),
    queryFn: async ({ signal }) => {
      const offset = (page - 1) * pageSize;
      return loadEncodePage(tab, offset, pageSize, async (query) => {
        try {
          return await listEncodeJobs(query, { signal });
        } catch (err) {
          if (err instanceof ApiError) throw new Error("Failed to load encode jobs");
          throw err;
        }
      });
    },
    refetchInterval: (query) =>
      status.data?.running || query.state.data?.items.some((j) => j.status === "running")
        ? 5000
        : 60000,
  });
  useEventStream({
    handlers: {
      "encode.updated": () => {
        void qc.invalidateQueries({ queryKey: qk.encode.all });
      },
    },
    onReconnect: () => {
      void qc.invalidateQueries({ queryKey: qk.encode.all });
    },
  });
  const action = useMutation({
    mutationFn: async ({
      action,
      id,
    }: {
      action: "scan" | "pause" | "resume" | "cancel" | "retry";
      id?: string;
    }) => {
      try {
        if (action === "scan") await scanEncodeLibrary();
        else if (action === "pause") await pauseEncodeQueue();
        else if (action === "resume") await resumeEncodeQueue();
        else if (action === "cancel") await cancelEncodeJob(id!);
        else await retryEncodeJob(id!);
      } catch (err) {
        if (err instanceof ApiError) {
          throw new Error(
            apiErrorDetail(
              { detail: err.detail },
              `Could not ${action} encodes. Check the server and try again.`,
            ),
          );
        }
        throw err;
      }
      return action;
    },
    onError: (err) => toast.error(err.message),
    onSuccess: async (name) => {
      toast.success(name === "scan" ? "Encode scan queued" : "Encode queue updated");
      await qc.invalidateQueries({ queryKey: qk.encode.all });
      await qc.invalidateQueries({ queryKey: qk.diagnostics.encode() });
    },
  });
  const bulk = useMutation({
    mutationFn: ({ action, items }: { action: "cancel" | "retry"; items: EncodeJob[] }) =>
      bulkMutate(items, (j) =>
        action === "cancel" ? cancelEncodeJob(j.id) : retryEncodeJob(j.id),
      ),
    onSuccess: async ({ ok, failed }, { action }) => {
      const verb = action === "cancel" ? "cancelled" : "queued again";
      if (failed === 0) toast.success(`${ok} encode${ok !== 1 ? "s" : ""} ${verb}`);
      else if (ok === 0) toast.error(`Could not ${action} the selected encodes. Try again.`);
      else toast.warning(`${ok} ${verb}, ${failed} failed`);
      await qc.invalidateQueries({ queryKey: qk.encode.all });
      await qc.invalidateQueries({ queryKey: qk.diagnostics.encode() });
    },
  });
  return { status, jobs, action, bulk };
}
