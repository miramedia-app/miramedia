import { expect, it } from "vitest";

import type { AcquisitionExplanationEvent } from "@/lib/api/gen/models";
import { explanationEventText } from "./acquisition-explanation";

function event(values: Partial<AcquisitionExplanationEvent>): AcquisitionExplanationEvent {
  return values as AcquisitionExplanationEvent;
}

it("shows each rule that changed the score with its sign", () => {
  expect(explanationEventText(event({ kind: "quality", name: "1080p", delta: 50 }))).toBe(
    "Quality 1080p: +50",
  );
  expect(
    explanationEventText(
      event({
        kind: "title_rule",
        name: "avoid_cam",
        ruleset_name: "Default",
        matched: true,
        delta: -10000,
      }),
    ),
  ).toBe("avoid_cam (Default): -10000");
});

it("hides a rule that did not match and explains a limit", () => {
  expect(
    explanationEventText(event({ kind: "flag_rule", name: "freeleech", matched: false })),
  ).toBeNull();
  expect(explanationEventText(event({ kind: "gate", seeders: 0, seeder_limit: 2 }))).toBe(
    "0 seeders, limit 2",
  );
  expect(explanationEventText(event({ kind: "quality", dropped: true, name: null }))).toBe(
    "Quality without a matching option is not permitted",
  );
});
