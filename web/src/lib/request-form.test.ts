import { describe, expect, it } from "vitest";
import { parseSeasons, requestQualityLabel, seasonsLabel } from "./request-form";

describe("parseSeasons", () => {
  it.each([
    ["", []],
    ["2", [2]],
    ["3, 1, 3", [1, 3]],
    ["1, 3-5", [1, 3, 4, 5]],
    ["0", [0]],
    ["1,,2,", [1, 2]],
  ])("reads %j", (text, seasons) => {
    expect(parseSeasons(text)).toEqual(seasons);
  });

  it.each(["one", "5-3", "1.5", "-1", "1-9999", "12345"])("refuses %j", (text) => {
    expect(parseSeasons(text)).toBeNull();
  });
});

it("names the seasons and the quality", () => {
  expect(seasonsLabel([])).toBe("");
  expect(seasonsLabel([2])).toBe("Season 2");
  expect(seasonsLabel([1, 3])).toBe("Seasons 1, 3");
  expect(requestQualityLabel(null)).toBe("Default");
  expect(requestQualityLabel(2)).toBe("1080p");
});
