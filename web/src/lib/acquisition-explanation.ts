import type { AcquisitionExplanationEvent, GateStage } from "@/lib/api/gen/models";
import { formatBytes } from "@/lib/status";

const REJECTION_TEXT: Record<GateStage, string> = {
  minimum_seeders: "Too few seeders.",
  maximum_seeders: "Too many seeders.",
  size_limits: "The size is outside the limits.",
  relevance: "The name does not match the title.",
  tv_marker_custom_query: "The name shows no season or episode.",
  tv_marker_movie: "The name is an episode, not a movie.",
  year_movie: "The year does not match the movie.",
  quality_codec: "The quality or codec is not permitted.",
  score_non_positive: "The score is zero or less.",
};

export function rejectionText(stage: GateStage | null | undefined): string {
  return stage ? REJECTION_TEXT[stage] : "Rejected.";
}

function signed(delta: number): string {
  return delta > 0 ? `+${delta}` : String(delta);
}

/** One line for a fact that decided something. Null for a rule without effect. */
export function explanationEventText(event: AcquisitionExplanationEvent): string | null {
  const delta = event.delta ?? 0;
  switch (event.kind) {
    case "gate":
      if (event.seeder_limit != null)
        return `${event.seeders ?? "Unknown"} seeders, limit ${event.seeder_limit}`;
      if (event.size_bytes != null)
        return `${formatBytes(event.size_bytes)}, limits ${event.min_size_mb ?? 0} to ${event.max_size_mb || "any"} MB`;
      if (event.media_year != null) return `The year of the movie is ${event.media_year}`;
      return null;
    case "quality":
    case "codec": {
      const label = event.kind === "quality" ? "Quality" : "Codec";
      if (event.dropped)
        return `${label} ${event.name ?? "without a matching option"} is not permitted`;
      return event.name ? `${label} ${event.name}: ${signed(delta)}` : null;
    }
    case "title_rule":
    case "flag_rule":
      return event.matched ? `${event.name} (${event.ruleset_name}): ${signed(delta)}` : null;
    case "language_rejected":
      return event.matched ? `Rejected language ${event.name}: ${signed(delta)}` : null;
    case "language_preferred":
      return event.matched ? `Preferred language ${event.name}: ${signed(delta)}` : null;
    case "recency":
      return event.matched ? `${event.age} days old: ${signed(delta)}` : null;
    default:
      return null;
  }
}
