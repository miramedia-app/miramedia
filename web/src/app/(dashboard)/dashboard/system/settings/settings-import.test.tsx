// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";
import { useSettingsEditor, type ImportMode, type SettingsSnapshot } from "./use-settings-editor";

const IMPORT_FAILED = "Failed to import settings";
const SERVER_REASON = "The file has version 2 of the export format.";
const SECRET = "credential-do-not-leak";

const beforeSettings = { marker: "settings-before" };
const afterSettings = { marker: "settings-after" };
const beforeFeatures = { marker: "features-before" };
const afterFeatures = { marker: "features-after" };

const mocks = vi.hoisted(() => ({
  toastError: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: {
    error: (...args: unknown[]) => mocks.toastError(...args),
    success: (...args: unknown[]) => mocks.toastSuccess(...args),
  },
}));

const IMPORT = "POST /api/v1/system/settings/import";
let api: ReturnType<typeof stubApiFetch>;
let refreshQueries = false;
let settingsReads = 0;
let featuresReads = 0;
let clickedInput: HTMLInputElement | undefined;
const unhandledRejections: unknown[] = [];

function onUnhandledRejection(reason: unknown) {
  unhandledRejections.push(reason);
}

function settingsFixture(): SettingsSnapshot {
  return {
    auth: { session_timeout: 30, openid_connect: { enabled: false } },
    misc: { movie_directory: "/movies", naming: {} },
  };
}

function createClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

function SettingsProbe() {
  useQuery({
    queryKey: ["system", "settings"],
    queryFn: async () => {
      settingsReads += 1;
      return refreshQueries ? afterSettings : beforeSettings;
    },
  });
  useQuery({
    queryKey: ["features"],
    queryFn: async () => {
      featuresReads += 1;
      return refreshQueries ? afterFeatures : beforeFeatures;
    },
  });
  return null;
}

function mountEditor(settings: SettingsSnapshot) {
  const qc = createClient();
  const rendered = renderHook(
    (props: { settings: SettingsSnapshot }) =>
      useSettingsEditor({ settings: props.settings, loaded: true }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={qc}>
          <SettingsProbe />
          {children}
        </QueryClientProvider>
      ),
      initialProps: { settings },
    },
  );
  return { qc, ...rendered };
}

async function readyEditor() {
  const settings = settingsFixture();
  const mounted = mountEditor(settings);
  await waitFor(() => expect(mounted.result.current.auth).toEqual(settings.auth));
  await waitFor(() => {
    expect(mounted.qc.getQueryData(["system", "settings"])).toBe(beforeSettings);
    expect(mounted.qc.getQueryData(["features"])).toBe(beforeFeatures);
  });
  return {
    ...mounted,
    settingsBaseline: settingsReads,
    featuresBaseline: featuresReads,
  };
}

function gateFile() {
  let resolveText: (value: string) => void = () => {};
  let rejectText: (reason?: unknown) => void = () => {};
  const promise = new Promise<string>((resolve, reject) => {
    resolveText = resolve;
    rejectText = reject;
  });
  return {
    file: { text: () => promise },
    resolveText,
    rejectText,
  };
}

function deferred<T>() {
  let resolveValue: (value: T) => void = () => {};
  let rejectValue: (reason?: unknown) => void = () => {};
  const promise = new Promise<T>((resolve, reject) => {
    resolveValue = resolve;
    rejectValue = reject;
  });
  return { promise, resolveValue, rejectValue };
}

function takeClickedInput(): HTMLInputElement {
  const input = clickedInput;
  if (!input) throw new Error("file input was not created");
  return input;
}

async function chooseFile(pickImportFile: () => void, file: { text: () => Promise<string> }) {
  clickedInput = undefined;
  act(() => {
    pickImportFile();
  });
  const input = takeClickedInput();
  expect(input.type).toBe("file");
  expect(input.accept).toBe("application/json,.json");
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  await act(async () => {
    input.onchange?.(new Event("change"));
  });
}

async function answer(
  result: { current: ReturnType<typeof useSettingsEditor> },
  mode: ImportMode | null,
) {
  await waitFor(() => expect(result.current.answerImport).not.toBeNull());
  await act(async () => result.current.answerImport?.(mode));
}

function expectSecretHidden() {
  const rendered = JSON.stringify([
    ...mocks.toastError.mock.calls,
    ...mocks.toastSuccess.mock.calls,
  ]);
  expect(rendered).not.toContain(SECRET);
}

function expectQueriesUnchanged(
  qc: QueryClient,
  settingsBaseline: number,
  featuresBaseline: number,
) {
  expect(qc.getQueryData(["system", "settings"])).toBe(beforeSettings);
  expect(qc.getQueryData(["features"])).toBe(beforeFeatures);
  expect(settingsReads).toBe(settingsBaseline);
  expect(featuresReads).toBe(featuresBaseline);
}

const validOverrides = {
  password: "keep-me",
  misc: { movie_directory: "/imported", tags: [null, "a"] },
  enabled: false,
};
const validText = JSON.stringify({ overrides: validOverrides });

describe("useSettingsEditor import", () => {
  beforeEach(() => {
    refreshQueries = false;
    settingsReads = 0;
    featuresReads = 0;
    unhandledRejections.length = 0;
    clickedInput = undefined;
    api = stubApiFetch({ [IMPORT]: () => ({ body: {} }) });
    mocks.toastError.mockReset();
    mocks.toastSuccess.mockReset();
    vi.spyOn(document, "createElement").mockImplementation((tagName: string) => {
      const element = Document.prototype.createElement.call(document, tagName);
      if (element instanceof HTMLInputElement) clickedInput = element;
      return element;
    });
    vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(() => undefined);
    process.on("unhandledRejection", onUnhandledRejection);
  });

  afterEach(() => {
    cleanup();
    process.off("unhandledRejection", onUnhandledRejection);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    expect(unhandledRejections).toEqual([]);
  });

  it("releases pending state when the file read fails, then a later import succeeds", async () => {
    const { result, qc, settingsBaseline, featuresBaseline } = await readyEditor();
    expect(result.current.importing).toBe(false);

    const failed = gateFile();
    await chooseFile(() => result.current.pickImportFile(), failed.file);
    await waitFor(() => expect(result.current.importing).toBe(true));
    await act(async () => {
      failed.rejectText(new Error(`read failed ${SECRET}`));
    });
    await waitFor(() => expect(result.current.importing).toBe(false));

    expect(mocks.toastError).toHaveBeenCalledWith(IMPORT_FAILED);
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expect(result.current.answerImport).toBeNull();
    expect(api.callsTo(IMPORT)).toHaveLength(0);
    expectSecretHidden();
    expectQueriesUnchanged(qc, settingsBaseline, featuresBaseline);

    const succeeded = gateFile();
    await chooseFile(() => result.current.pickImportFile(), succeeded.file);
    await waitFor(() => expect(result.current.importing).toBe(true));
    refreshQueries = true;
    await act(async () => {
      succeeded.resolveText(validText);
    });
    await answer(result, "merge");
    await waitFor(() => expect(result.current.importing).toBe(false));

    expect(result.current.importing).toBe(false);
    expect(api.callsTo(IMPORT)).toHaveLength(1);
    expect(api.callsTo(IMPORT)[0].body).toEqual({ overrides: validOverrides, mode: "merge" });
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Settings imported (merge)");
    expect(qc.getQueryData(["system", "settings"])).toEqual(afterSettings);
    expect(qc.getQueryData(["features"])).toEqual(afterFeatures);
    expect(qc.getQueryData(["system", "settings"])).not.toBe(beforeSettings);
    expect(settingsReads).toBe(settingsBaseline + 1);
    expect(featuresReads).toBe(featuresBaseline + 1);
    expectSecretHidden();
  });

  it("imports nothing when the administrator cancels", async () => {
    const { result, qc, settingsBaseline, featuresBaseline } = await readyEditor();
    const gate = gateFile();
    await chooseFile(() => result.current.pickImportFile(), gate.file);
    await act(async () => {
      gate.resolveText(validText);
    });
    await answer(result, null);
    await waitFor(() => expect(result.current.importing).toBe(false));

    expect(result.current.mutationPending).toBe(false);
    expect(result.current.answerImport).toBeNull();
    expect(api.callsTo(IMPORT)).toHaveLength(0);
    expect(mocks.toastError).not.toHaveBeenCalled();
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expectQueriesUnchanged(qc, settingsBaseline, featuresBaseline);
  });

  it("releases pending state when the file is not an overrides object", async () => {
    const { result, qc, settingsBaseline, featuresBaseline } = await readyEditor();
    const gate = gateFile();
    await chooseFile(() => result.current.pickImportFile(), gate.file);
    await waitFor(() => expect(result.current.importing).toBe(true));
    await act(async () => {
      gate.resolveText("null");
    });
    await waitFor(() => expect(result.current.importing).toBe(false));

    expect(mocks.toastError).toHaveBeenCalledWith('File missing "overrides" object');
    expect(mocks.toastError).not.toHaveBeenCalledWith(IMPORT_FAILED);
    expect(result.current.answerImport).toBeNull();
    expect(api.callsTo(IMPORT)).toHaveLength(0);
    expectQueriesUnchanged(qc, settingsBaseline, featuresBaseline);
  });

  it("releases pending state when the import request is rejected", async () => {
    const { result, qc, settingsBaseline, featuresBaseline } = await readyEditor();
    const post = deferred<ApiReply>();
    api.routes[IMPORT] = () => post.promise;
    const gate = gateFile();
    await chooseFile(() => result.current.pickImportFile(), gate.file);
    await waitFor(() => expect(result.current.importing).toBe(true));
    await act(async () => {
      gate.resolveText(validText);
    });
    await answer(result, "merge");
    await waitFor(() => expect(api.callsTo(IMPORT)).toHaveLength(1));
    expect(result.current.importing).toBe(true);
    expect(api.callsTo(IMPORT)[0].body).toEqual({ overrides: validOverrides, mode: "merge" });

    await act(async () => {
      post.rejectValue(new Error(`transport ${SECRET}`));
    });
    await waitFor(() => expect(result.current.importing).toBe(false));

    expect(mocks.toastError).toHaveBeenCalledWith(IMPORT_FAILED);
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expectSecretHidden();
    expectQueriesUnchanged(qc, settingsBaseline, featuresBaseline);
  });

  it("shows the reason of the server, keeps settings data, and stays usable", async () => {
    const { result, qc, settingsBaseline, featuresBaseline } = await readyEditor();
    const post = deferred<ApiReply>();
    api.routes[IMPORT] = () => post.promise;
    const gate = gateFile();
    await chooseFile(() => result.current.pickImportFile(), gate.file);
    await waitFor(() => expect(result.current.importing).toBe(true));
    await act(async () => {
      gate.resolveText(validText);
    });
    await answer(result, "replace");
    await waitFor(() => expect(api.callsTo(IMPORT)).toHaveLength(1));
    expect(result.current.importing).toBe(true);

    await act(async () => {
      post.resolveValue({ status: 400, body: { detail: SERVER_REASON } });
    });
    await waitFor(() => expect(result.current.importing).toBe(false));

    expect(api.callsTo(IMPORT)[0].body).toEqual({ overrides: validOverrides, mode: "replace" });
    expect(mocks.toastError).toHaveBeenCalledWith(`Import rejected: ${SERVER_REASON}`);
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expectSecretHidden();
    expectQueriesUnchanged(qc, settingsBaseline, featuresBaseline);
    expect(result.current.importing).toBe(false);
  });
});
