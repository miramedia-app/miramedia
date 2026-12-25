import { describe, expect, it } from "vitest";
import { updateStatusText } from "./updates-tab";

describe("updateStatusText", () => {
  it("says that this is the latest version only after a check that found a release", () => {
    expect(updateStatusText({ enabled: true, latest_version: "1.2.3" })).toBe(
      "You are on the latest version.",
    );
  });

  it("does not claim a result after a failed check", () => {
    const failed = updateStatusText({ enabled: true, latest_version: null, last_success_at: null });
    expect(failed).toContain("not known");
    expect(failed).toContain("No check was successful");
    expect(
      updateStatusText({
        enabled: true,
        latest_version: null,
        last_success_at: "2026-01-02T03:04:05Z",
      }),
    ).toContain("2026");
  });

  it("does not claim a result when the checks are off", () => {
    expect(updateStatusText({ enabled: false, latest_version: null })).toBe(
      "Update checks are off.",
    );
  });
});
