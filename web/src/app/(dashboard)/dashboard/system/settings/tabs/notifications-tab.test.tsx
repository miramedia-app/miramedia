// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NotificationsTab } from "./notifications-tab";

const LABEL = "Allow self-signed certificate";

function renderTab(smtp: Record<string, unknown>) {
  const setNotificationsPath = vi.fn();
  render(
    <NotificationsTab
      notifications={{ smtp_config: smtp }}
      setNotificationsPath={setNotificationsPath}
    />,
  );
  return setNotificationsPath;
}

afterEach(cleanup);

describe("NotificationsTab self-signed certificate switch", () => {
  it("is off by default and writes the setting when switched on", () => {
    const setNotificationsPath = renderTab({ use_tls: true });
    const control = screen.getByRole("switch", { name: LABEL });
    expect(control.getAttribute("aria-checked")).toBe("false");

    fireEvent.click(control);

    expect(setNotificationsPath).toHaveBeenCalledWith(["smtp_config", "allow_self_signed"], true);
  });

  it("shows a stored value", () => {
    renderTab({ use_tls: true, allow_self_signed: true });
    expect(screen.getByRole("switch", { name: LABEL }).getAttribute("aria-checked")).toBe("true");
  });

  it("is hidden when TLS is off", () => {
    renderTab({ use_tls: false });
    expect(screen.queryByRole("switch", { name: LABEL })).toBeNull();
  });
});

describe("NotificationsTab retention", () => {
  function RetentionHarness({
    stored,
    onWrite,
  }: {
    stored: number;
    onWrite: (v: unknown) => void;
  }) {
    const [days, setDays] = React.useState<unknown>(stored);
    return (
      <NotificationsTab
        notifications={{ native: { retention_days: days } }}
        setNotificationsPath={(path, value) => {
          if (path.join(".") !== "native.retention_days") return;
          setDays(value);
          onWrite(value);
        }}
      />
    );
  }

  const retentionInput = () =>
    screen.getByText("Retention (days)").parentElement!.querySelector("input")!;

  it("shows a stored 0", () => {
    render(<RetentionHarness stored={0} onWrite={() => {}} />);
    expect(retentionInput().value).toBe("0");
  });

  it("shows a typed 0 and writes it as 0", () => {
    const written: unknown[] = [];
    render(<RetentionHarness stored={30} onWrite={(v) => written.push(v)} />);
    fireEvent.change(retentionInput(), { target: { value: "0" } });

    expect(retentionInput().value).toBe("0");
    expect(written).toEqual([0]);
  });
});
