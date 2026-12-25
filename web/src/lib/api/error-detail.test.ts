import { describe, expect, it } from "vitest";

import { apiErrorDetail, validationErrorText } from "@/lib/api/error-detail";
import { ApiError } from "@/lib/api/fetch";

describe("apiErrorDetail", () => {
  it("prefers a FastAPI string detail", () => {
    expect(apiErrorDetail({ detail: "already exists" }, "fallback")).toBe("already exists");
  });

  it("falls back when detail is missing or not a string", () => {
    expect(apiErrorDetail(undefined, "fallback")).toBe("fallback");
    expect(apiErrorDetail({ detail: [{ msg: "x" }] }, "fallback")).toBe("fallback");
    expect(apiErrorDetail({ detail: "  " }, "fallback")).toBe("fallback");
  });
});

describe("validationErrorText", () => {
  it("names the field and the reason of the first problem", () => {
    const error = new ApiError(422, {
      detail: [
        { loc: ["body", "misc", "timezone"], msg: "Value error, Unknown timezone" },
        { loc: ["body", "misc", "x"], msg: "other" },
      ],
    });
    expect(validationErrorText(error)).toBe("misc.timezone: Unknown timezone");
  });

  it("gives nothing for each other error", () => {
    expect(validationErrorText(new ApiError(409, { detail: "changed" }))).toBeUndefined();
    expect(validationErrorText(new Error("x"))).toBeUndefined();
  });
});
