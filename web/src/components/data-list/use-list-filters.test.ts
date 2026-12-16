import { describe, expect, it } from "vitest";

import type { ActiveFilter } from "./types";
import { parseFilterParam, serializeFilters } from "./use-list-filters";

describe("parseFilterParam", () => {
  it("returns no filters for empty input", () => {
    expect(parseFilterParam(null)).toEqual([]);
    expect(parseFilterParam("")).toEqual([]);
    expect(parseFilterParam("   ")).toEqual([]);
    expect(parseFilterParam("status:")).toEqual([]);
  });

  it("parses positive and negative filters", () => {
    expect(parseFilterParam("status:open,closed&!genre:horror")).toEqual([
      { facetId: "status", operator: "includes", values: ["open", "closed"] },
      { facetId: "genre", operator: "excludes", values: ["horror"] },
    ]);
  });

  it("keeps valid Unicode values", () => {
    expect(parseFilterParam(`title:${encodeURIComponent("カフェ")}`)).toEqual([
      { facetId: "title", operator: "includes", values: ["カフェ"] },
    ]);
  });

  it("decodes inner commas, ampersands, and colons", () => {
    expect(parseFilterParam("genre:sci-fi%2C%20drama,a%26b,x%3Ay")).toEqual([
      { facetId: "genre", operator: "includes", values: ["sci-fi, drama", "a&b", "x:y"] },
    ]);
  });

  it("drops incomplete percent escapes and keeps valid tokens", () => {
    expect(() => parseFilterParam("status:open,%,%2,%2G&genre:drama")).not.toThrow();
    expect(parseFilterParam("status:open,%,%2,%2G&genre:drama")).toEqual([
      { facetId: "status", operator: "includes", values: ["open"] },
      { facetId: "genre", operator: "includes", values: ["drama"] },
    ]);
  });

  it("drops invalid UTF-8 escapes", () => {
    expect(() => parseFilterParam("title:%FF,%80,%C0%80")).not.toThrow();
    expect(parseFilterParam("title:%FF,%80,%C0%80")).toEqual([]);
  });

  it("keeps valid tokens when a facet mixes valid and invalid values", () => {
    expect(parseFilterParam("status:open,%ZZ,closed&!genre:%FF,horror")).toEqual([
      { facetId: "status", operator: "includes", values: ["open", "closed"] },
      { facetId: "genre", operator: "excludes", values: ["horror"] },
    ]);
  });

  it("omits a facet when every value token is invalid", () => {
    expect(parseFilterParam("status:%ZZ,%&genre:drama")).toEqual([
      { facetId: "genre", operator: "includes", values: ["drama"] },
    ]);
  });
});

describe("serializeFilters", () => {
  it("round-trips valid filters through URLSearchParams", () => {
    const filters: ActiveFilter[] = [
      { facetId: "genre", operator: "includes", values: ["sci-fi, drama", "a&b", "x:y", "カフェ"] },
      { facetId: "status", operator: "excludes", values: ["done", "%2C"] },
    ];

    const params = new URLSearchParams();
    params.set("f", serializeFilters(filters));

    expect(parseFilterParam(params.get("f"))).toEqual(filters);
  });
});
