// Only these ten public-domain posters and the silent excerpt can appear in the library.
// See content/docs/screenshot-sources.mdx for the individual Commons records.
import { SHELL_FEATURES } from "../../e2e/fixtures.ts";
import { createEncodeMockState, encodeApiRoutes } from "../../e2e/encode-fixtures.ts";
import { settingsRoutes } from "./settings.mjs";
import { readFileSync } from "node:fs";
export const { version } = JSON.parse(
  readFileSync(new URL("../../package.json", import.meta.url), "utf8"),
);
const recoveryRevision = "bd9c2b8d691a";
export const now = new Date("2026-10-01T18:00:00Z");
const ago = (minutes) => new Date(now.getTime() - minutes * 60_000).toISOString();

const titles = [
  ["houdini", "The Master Mystery", 1918, "0010446", 15],
  ["cross", "Mystery of the Double Cross", 1917, "0008355", 15],
  ["raider", "The Lightning Raider", 1919, "0010357", 15],
  ["pauline", "The Perils of Pauline", 1914, "0004465", 20],
  ["elaine", "The Exploits of Elaine", 1914, "0003897", 14],
  ["general", "The General", 1926, "0017925", 0],
  ["phantom", "The Phantom of the Opera", 1925, "0016220", 0],
  ["circus", "The Circus", 1928, "0018773", 0],
  ["world", "The Lost World", 1925, "0016039", 0],
  ["train", "The Great Train Robbery", 1903, "0000439", 0],
];
function id(i) {
  return "eee00000-0000-4000-8000-" + String(i).padStart(12, "0");
}
export const media = titles.map(([key, name, year, imdbNumber, episodeCount], i) => ({
  key,
  name,
  year,
  imdb_id: "tt" + imdbNumber,
  id: id(i + 1),
  episodeCount,
  external_id: "tt" + imdbNumber,
  metadata_provider: "native",
  poster_path: "/api/v1/static/image/" + id(i + 1),
  overview: "Silent cinema",
  added: ![1, 3, 6].includes(i),
  original_language: "en",
  skipped: false,
  prune_exempt: false,
  library: episodeCount ? "Serials" : "Silent cinema",
  vote_average: null,
  genres: null,
  cast: null,
  downloaded: ![1, 3, 5, 6, 8].includes(i),
  ended: true,
  continuous_download: null,
  list_progress_status: i === 4 ? "partial" : "complete",
  downloaded_episode_count: i === 4 ? 6 : episodeCount,
  wanted_episode_count: i === 4 ? 8 : episodeCount,
  seasons: [],
}));
const [houdini, cross, raider, pauline, elaine, general, phantom, circus, world, train] = media;
Object.assign(elaine, {
  overview:
    "After her father's death, Elaine Dodge joins detective Craig Kennedy in the hunt for a criminal known as the Clutching Hand.",
  cast: ["Pearl White", "Arnold Daly", "Creighton Hale"],
  genres: ["Mystery", "Adventure"],
});
Object.assign(train, {
  overview:
    "Four outlaws take over a telegraph office and hold up a train. The operator's daughter arrives just in time to help him sound the alarm.",
  genres: ["Western", "Action"],
  cast: ["Justus D. Barnes", "Gilbert M. Anderson"],
  runtime: 13,
  release_date: "1903-12-01",
});
const episodes = [
  "The Clutching Hand",
  "The Twilight Sleep",
  "The Vanishing Jewels",
  "The Frozen Safe",
  "The Poisoned Room",
  "The Vampire",
  "The Double Trap",
  "The Hidden Voice",
  "The Death Ray",
  "The Life Current",
  "The Hour of Three",
  "The Blood Crystals",
  "The Devil Worshippers",
  "The Reckoning",
].map((title, i) => ({
  id: id(100 + i),
  title,
  number: i + 1,
  downloaded: i < 6,
  skipped: false,
  status: i < 6 ? "downloaded" : "wanted",
  air_date: new Date(Date.UTC(1914, 11, 28 + 7 * i)).toISOString().slice(0, 10),
  overview: "",
}));
const season = {
  id: id(70),
  number: 1,
  downloaded: false,
  skipped: false,
  status: "wanted",
  episodes,
};
const file = (m, i) => ({
  id: id(200 + i),
  quality: 3,
  codec: "h264",
  file_name: m.name + " (" + m.year + ").mp4",
  hdr: false,
  source: "",
  variant: "",
  extra: "",
  import_status: "imported",
  attempt_count: 1,
  imported: true,
  status: "downloaded",
  file_status: "imported",
  torrent_id: null,
});
const trainFile = {
  ...file(train, 90),
  file_name: "The Great Train Robbery (1903).webm",
  movie_id: train.id,
  quality: 4,
  codec: "vp9",
};

const users = ["demo", "alex", "sam", "casey"].map((who, i) => ({
  id: id(20 + i),
  email: who + "@film.test",
  is_active: true,
  is_superuser: !i,
  is_verified: true,
  last_login_at: ago([2, 25, 180, 1380][i]),
  movie_libraries: i === 1 ? ["Silent cinema"] : null,
  show_libraries: null,
}));
const requests = [cross, pauline, phantom, world, general, circus].map((m, i) => ({
  id: id(300 + i),
  media_type: m.episodeCount ? "show" : "movie",
  title: m.name,
  external_id: m.external_id,
  imdb_id: m.imdb_id,
  metadata_provider: "native",
  status: ["pending", "pending", "approved", "downloading", "downloading", "downloaded"][i],
  season_numbers: i === 0 ? [1] : [],
  wanted_quality: [2, 3, null, 2, 3, 2][i],
  requested_by_id: users[1 + (i % 3)].id,
  requested_by_username: users[1 + (i % 3)].email,
  source: "native",
  created_at: ago([15, 68, 152, 353, 560, 1550][i]),
  updated_at: ago(5),
  note: ["For film night", "All chapters", null, null, null, null][i],
}));
const progress = { total: 1, imported: 0, failed: 0, ambiguous: 0, pending: 1, last_error: null };
const downloads = [world, general, elaine, circus, train].map((m, i) => ({
  id: id(400 + i),
  title:
    m.name +
    " " +
    m.year +
    (m.episodeCount ? " S01E07" : "") +
    " " +
    ["1080p", "720p", "720p", "1080p", "480p"][i],
  status: [2, 2, 2, 1, 1][i],
  progress: [72, 39, 14, 100, 100][i],
  num_seeds: [13, 9, 6, 0, 0][i],
  num_peers: [3, 4, 1, 0, 0][i],
  download_speed: [2850500, 1890500, 697320, 0, 0][i],
  quality: [2, 3, 3, 2, 4][i],
  hash: "",
  usenet: false,
  variant: "",
  media: {
    media_type: m.episodeCount ? "show" : "movie",
    media_id: m.id,
    media_name: m.name,
    media_year: m.year,
    metadata_provider: "native",
    seasons: m.episodeCount ? [1] : null,
    episodes: m.episodeCount ? [7] : null,
  },
  import_progress: i < 3 ? progress : { ...progress, imported: 1, pending: 0 },
}));
const lists = [
  [
    "Silent film night",
    "Comedies and adventures from the silent era.",
    [circus, train, houdini, elaine, raider],
  ],
  ["Cliffhangers", "One chapter at a time.", [elaine, raider, houdini]],
  ["Early Westerns", "From the Edison archive.", [train]],
].map(([name, description, entries], i) => ({
  id: id(500 + i),
  name,
  description,
  created_at: ago(3000),
  updated_at: ago(300),
  item_count: entries.length,
  cover_poster_media_id: entries[0].id,
  items: entries.map((m, j) => ({
    id: id(510 + 10 * i + j),
    position: j,
    media_kind: m.episodeCount ? "show" : "movie",
    media_id: m.id,
    title: m.name,
    year: m.year,
    poster_media_id: m.id,
    watched: false,
    position_ms: 0,
    duration_ms: m === train ? 807709 : 4320000,
    file_id: m.episodeCount ? null : m === train ? trainFile.id : id(291),
    next_episode: m.episodeCount
      ? {
          media_id: id(102),
          episode_title: m === elaine ? episodes[2].title : null,
          season_number: 1,
          episode_number: 3,
          file_id: id(202),
          duration_ms: 1150000,
        }
      : null,
  })),
}));
export const routeIds = { showId: elaine.id, movieId: train.id, watchlistId: lists[0].id };
const hits = ["1080p H.264", "720p H.265", "720p H.264", "480p VP9"].map((q, i) => ({
  id: id(800 + i),
  title: "The Great Train Robbery (1903) " + q,
  seeders: [21, 13, 8, 4][i],
  flags: [],
  size: [536870912, 291504128, 276824064, 81798000][i],
  usenet: false,
  age: 9 + i,
  score: [310, 220, 210, 100][i],
  indexer: "Archive",
  quality: [2, 3, 3, 4][i],
  episode: [],
  season: [],
}));
const preview = {
  group_id: id(899),
  title: hits[3].title,
  seeders: hits[3].seeders,
  size: hits[3].size,
  age: hits[3].age,
  score: hits[3].score,
  indexer: hits[3].indexer,
  quality: hits[3].quality,
  episode: [],
  season: [],
  source_count: 2,
  seen_seconds: 7200,
};
const stream =
  "event: preview\ndata: " +
  JSON.stringify({ results: [preview] }) +
  "\n\nevent: results\ndata: " +
  JSON.stringify({ source: "Archive", results: hits.slice(0, 3) }) +
  "\n\nevent: done\ndata: {}\n\n";
const scans = [train, circus, houdini, raider, elaine].map((m, i) => ({
  kind: "scan",
  id: id(900 + i),
  result: {
    directory:
      "/media/" + (m.episodeCount ? "serials" : "movies") + "/" + m.name + " (" + m.year + ")",
    detected_name: m.name,
    library_name: m.library,
    size_bytes: [78, 835, 2140, 1872, 1730][i] * 1048576,
    file_count: m.episodeCount || 1,
    candidates: [
      {
        media_type: m.episodeCount ? "show" : "movie",
        media_id: m.id,
        media_name: m.name,
        media_year: m.year,
        confidence: [1, 0.98, 0.95, 0.93, 0.84][i],
        breakdown: null,
      },
    ],
    provider_candidates: [],
    files: [],
    status: "pending",
  },
}));
const progressRows = [train, circus, elaine, houdini, raider].map((m, i) => ({
  file_id: m === train ? trainFile.id : id(940 + i),
  media_kind: m.episodeCount ? "episode" : "movie",
  media_id: m.episodeCount ? id(145 + i) : m.id,
  show_id: m.episodeCount ? m.id : null,
  show_name: m.episodeCount ? m.name : null,
  episode_number: m.episodeCount ? 3 : null,
  season_number: m.episodeCount ? 1 : null,
  episode_title: m === elaine ? "The Vanishing Jewels" : null,
  title: m.name,
  poster_media_id: m.id,
  year: m.year,
  position_ms: [317000, 2510000, 530000, 765000, 215000][i],
  duration_ms: [807709, 4320000, 1180000, 1070000, 1120000][i],
  activity_at: ago(i * 17 + 3),
  watched: false,
  started: true,
  watched_percent: [null, null, 33, 13, 12][i],
}));
const explanation = {
  version: "1",
  scope: "evaluator_only",
  context: "movie",
  media_id: train.id,
  generated_at: ago(0),
  elapsed_ms: 624,
  retrieval_cache_written: false,
  counts_exclude_pre_evaluator_filters: true,
  raw_count: 4,
  explained_count: 4,
  omitted_count: 0,
  trace_truncated: false,
  outside_scope: [],
  candidates: hits.map((h, i) => ({
    candidate_id: String(i + 1),
    title: h.title,
    indexer: h.indexer,
    match_basis: i === 0 ? "id" : "title",
    evidence:
      i === 0
        ? {
            stage: "final",
            observed_at: ago(60),
            category: "movie",
            review: false,
          }
        : null,
    outcome: i === 3 ? "rejected" : "accepted",
    rejection_stage: i === 3 ? "minimum_seeders" : null,
    final_score: i === 3 ? 0 : h.score,
    rank: i === 3 ? null : i + 1,
    tied_with_count: 1,
    trace_truncated: false,
    events: [
      {
        kind: "gate",
        stage: "minimum_seeders",
        seeders: i === 3 ? 1 : h.seeders,
        seeder_limit: 2,
        dropped: i === 3,
      },
      ...(i === 3
        ? []
        : [
            {
              kind: "quality",
              name: i === 0 ? "1080p (Full HD)" : "720p (HD)",
              matched: true,
              delta: i === 0 ? 300 : 200,
            },
            {
              kind: "codec",
              name: i === 1 ? "H.265" : "H.264",
              matched: true,
              delta: i === 1 ? 20 : 10,
            },
            { kind: "accepted", rank: i + 1, final_score: h.score },
          ]),
    ],
  })),
};
const feedSources = [
  ["prowlarr", "7", "Archive", 0],
  ["native", "eztv", "EZTV", 2],
].map(([backend, indexer_key, name, failures], i) => ({
  id: id(1500 + i),
  backend,
  indexer_key,
  name,
  enabled: true,
  consecutive_failures: failures,
  last_error: failures ? "HTTP 503" : null,
  last_success_at: ago(failures ? 47 : 4),
  next_poll_at: ago(failures ? -28 : -11),
}));
const feedItems = [
  [phantom.name + " 1925 1080p H.264", "would_grab", 310, phantom],
  [train.name + " 1903 720p H.264", "already_have", 210, train],
  [circus.name + " 1928 480p", "drop_score", -40, circus],
  ["Public Domain Shorts Volume 4 720p", "unmatched", null, null],
].map(([title, decision, score, movie], i) => ({
  id: id(1510 + i),
  source_id: feedSources[0].id,
  title,
  indexer: "Archive",
  size: [536870912, 279172874, 75161928, 408944640][i],
  usenet: false,
  seeders: [21, 8, 4, 12][i],
  age: 0,
  media_type: movie && "movie",
  media_id: movie && movie.id,
  media_name: movie && movie.name,
  decision,
  score,
  first_seen_at: ago(i * 15 + 4),
}));
const logItems = [
  [
    "viewing_sync.service",
    "viewing_sync_summary",
    { connector: "jellyfin", status: "success", items_seen: 1, unique_matches: 1 },
  ],
  [
    "feeds.service",
    "feed_poll_ok",
    { source: "prowlarr:archive", item_count: 1, advanced_watermark: true },
  ],
  [
    "feeds.service",
    "feed_decision",
    { indexer: "Archive", decision: "would_grab", score: 310, bound_media_id: train.id },
  ],
  [
    "media_service",
    "Auto-download: downloading The Circus (1928): The.Circus.1928.1080p.BluRay",
    {},
  ],
  [
    "media_service",
    "Quality upgrade: no better release of The Great Train Robbery in 3 result(s)",
    {},
  ],
].map(([mod, message, extra], i) => ({
  id: id(1110 + i),
  timestamp: ago(i * 5 + 3),
  level: "INFO",
  module: "miramedia." + mod,
  message,
  extra,
  correlation_id: null,
}));
const files = [train, elaine, raider, circus, houdini].map((m, i) => ({
  file_id: id(2000 + i),
  media_type: m.episodeCount ? "show" : "movie",
  media_id: m.id,
  media_title: m.name,
  episode: m.episodeCount ? "S01E01" : null,
  library: m.library,
  quality: [4, 3, 3, 2, 2][i],
  variant_tag: "",
  import_status: "imported",
  import_error: null,
  sha1: null,
  imported_at: ago(3050 + i * 200),
  last_attempt_at: ago(3050 + i * 200),
  torrent_id: null,
  state: "healthy",
  path: null,
}));
const missingFile = {
  ...files[0],
  file_id: id(2010),
  media_id: phantom.id,
  media_title: phantom.name,
  library: phantom.library,
  state: "missing",
};
const GB = 1073741824;
const encodePreview = {
  preview_id: id(2500),
  owner_user_id: id(1),
  kind: null,
  limit_files: 2000,
  time_budget_seconds: 1800,
  created_at: ago(12),
  queued_at: ago(12),
  started_at: ago(12),
  finished_at: ago(11),
  retain_until: ago(-1429),
  expired_at: null,
  policy: {
    target_video_codec: "hevc",
    target_audio_codec: "aac",
    target_container: "mkv",
    max_height: 1080,
    reencode_hdr: false,
    max_concurrent: 1,
    window_start: "",
    window_end: "",
    scan_interval_hours: 24,
    replace_only_if_smaller: true,
    crf: 20,
    preset: "medium",
  },
  wrapper_status: null,
  engine_status: "completed",
  cancel_state: "none",
  terminal: true,
  processed_count: 2,
  counts: { matches: 1, skipped_hdr: 0, would_encode: 1, probe_failed: 0, source_missing: 0 },
  counts_complete: true,
  truncated: false,
  truncation_reason: null,
  caveats: ["may_be_stale", "audio_channels_unknown", "embedded_subtitles_not_preserved"],
  failure_reason: null,
  failure_class: null,
  schema_version: 1,
};
const encodePreviewItems = [
  { file_id: id(2012), video_codec: "h264", hardlink_count: 2, embedded_subtitles: 3 },
  { file_id: id(2013), video_codec: "hevc", hardlink_count: 1, embedded_subtitles: 0 },
].map(({ video_codec, ...item }, i) => ({
  ...item,
  kind: "movie",
  disposition: i ? "matches" : "would_encode",
  mismatch_reason: i ? null : "codec",
  source_size_bytes: (5 - i) * GB,
  probed: {
    video_codec,
    audio_codec: "aac",
    container: "mkv",
    height: 1080,
    hdr: false,
    source: "mediainfo",
  },
  track_changes: i
    ? null
    : {
        video_codec: "hevc",
        downscale: false,
        audio: "copy_all_mapped_audio",
        container: "mkv",
        embedded_subtitles_preserved: false,
      },
  caveats: ["audio_channels_unknown"],
  error_class: null,
}));

function encodeRoutes() {
  const state = createEncodeMockState();
  state.jobs = state.jobs.slice(0, 6).map((v, i) => ({
    ...v,
    title: [
      circus.name + " (1928)",
      elaine.name + " S01E05",
      houdini.name + " S01E01",
      raider.name + " S01E04",
      train.name + " (1903)",
      elaine.name + " S01E02",
    ][i],
    kind: [0, 4].includes(i) ? "movie" : "episode",
    status: i === 0 ? "running" : i < 4 ? "pending" : "completed",
    error: null,
    output_size_bytes: i >= 4 ? 698000000 : null,
  }));

  return encodeApiRoutes(state);
}

const seasonFiles = episodes.slice(0, 6).map((ep, i) => ({
  ...file(elaine, i),
  episode_id: ep.id,
  file_name: elaine.name + " S01E0" + (i + 1) + ".mp4",
}));
const data = {
  ["streams/movies/" + train.id + "/probe"]: {
    direct_play: true,
    container: "webm",
    hls_playlist_url: null,
  },
  "users/me": users[0],
  users,
  "system/version": { version },
  features: {
    ...SHELL_FEATURES,
    downloads: true,
    subtitles: true,
    requests: true,
    encodes: true,
    encode: true,
  },
  "dashboard/summary": {
    shows: 3,
    movies: 4,
    torrents: 3,
    requests_pending: 2,
    imports_failed: 0,
    imports_ambiguous: 0,
  },
  "shows/recommended": media.filter((m) => m.episodeCount),
  "movies/recommended": [general, phantom, circus, train, world],
  "shows/libraries": ["Serials"],
  "movies/libraries": [
    { name: "Default", path: "/movies" },
    { name: "Silent cinema", path: "/movies/silent" },
  ],
  shows: media
    .filter((m) => m.episodeCount && m.added)
    .sort((a, b) => a.name.localeCompare(b.name)),
  movies: media
    .filter((m) => !m.episodeCount && m.added)
    .sort((a, b) => a.name.localeCompare(b.name)),
  ["shows/" + elaine.id + "/detail-bundle"]: {
    show: { ...elaine, seasons: [season] },
    torrents: [downloads[2]],
    subtitles_by_episode: {},
  },
  ["shows/" + elaine.id + "/torrents"]: [downloads[2]],
  ["seasons/" + season.id + "/files"]: seasonFiles,
  ["movies/" + train.id + "/detail-bundle"]: {
    movie: { ...train, torrents: [] },
    files: [trainFile],
    subtitles: [],
  },
  ["movies/" + train.id + "/torrents"]: [],
  ["subtitles/movies/" + train.id + "/files"]: [],
  watchlists: lists,
  ["watchlists/" + lists[0].id]: lists[0],
  requests: requests,
  "requests/count": { pending: 2 },
  torrents: downloads,
  notifications: [
    "Request complete: The Circus (1928) is ready to watch.",
    "Request approved: The Phantom of the Opera (1925) was approved.",
    "TV Show imported successfully: The Exploits of Elaine S01E06 was imported.",
    "Request complete: The Great Train Robbery (1903) is ready to watch.",
  ].map((message, i) => ({
    id: id(700 + i),
    message,
    category: i === 2 ? "library" : "requests",
    read: i > 1,
    timestamp: ago([5, 67, 165, 1222][i]),
  })),
  "notifications/unread-count": { unread: 2 },
  "notifications/preferences": { muted: [] },
  "users/me/tokens": [],
  "users/me/second-factor": { enabled: false, confirmed_at: null, recovery_codes_left: 0 },
  [`users/${users[1].id}/second-factor`]: {
    enabled: false,
    confirmed_at: null,
    recovery_codes_left: 0,
  },
  "users/me/sessions": [
    ["Macintosh Firefox/140.0", 0, 180],
    ["iPhone Safari/604.1", 166, 2700],
    ["Windows Chrome/140.0", 1335, 4100],
  ].map(([user_agent, used, created], i) => ({
    id: id(2701 + i),
    user_agent,
    last_used_at: ago(used),
    created_at: ago(created),
    expires_at: ago(-10_000),
    current: i === 0,
  })),
  "playback/progress": null,
  "playback/progress/all": [],
  "prune/preview": {
    eligible_count: 2,
    selected: [train, circus].map((m, i) => ({
      kind: "movie",
      media_id: m.id,
      title: m.name + " (" + m.year + ")",
      size_bytes: [81798000, 1073741824][i],
      reason: "Watched more than 90 days ago",
    })),
    volumes: [],
  },
  "prune/runs": [],
  "prune/replaced": [phantom, general].map((m, i) => ({
    kind: "movie",
    media_id: m.id,
    file_id: id(1350 + i),
    title: m.name + " (" + m.year + ")",
    file: ["720p", "480p"][i],
    kept: ["1080p", "1080p [h265]"][i],
    size_bytes: [943718400, 524288000][i],
    replaced_at: ago((i + 5) * 1440),
  })),
  feeds: {
    enabled: true,
    start_downloads: false,
    poll_interval_minutes: 15,
    sources: feedSources,
    decisions: { would_grab: 6, already_have: 21, drop_score: 9, unmatched: 188 },
    accuracy: { matched_titles: 5, downloaded_titles: 4, average_lead_minutes: 38 },
  },
  "feeds/items": { items: feedItems, total: feedItems.length, offset: 0, limit: 50 },
  "prune/recycle-bin": [phantom, general].map((m, i) => ({
    id: id(1300 + i),
    kind: "movie",
    media_id: m.id,
    title: m.name + " (" + m.year + ")",
    size_bytes: [1181116006, 943718400][i],
    deleted_at: ago((i + 1) * 1440),
    expires_at: ago((i - 13) * 1440),
  })),
  imports: { total: scans.length, offset: 0, limit: 200, items: scans },
  "imports/scan/status": { state: "idle", items_found: 5, last_error: null },
  "imports/counts": { importing: 0, import_total: 0 },
  "playback/watch-next": progressRows.slice(2),
  ...Object.fromEntries(media.map((m) => ["movies/lookup/" + m.imdb_id, m])),
  "system/logs": { items: logItems, total: logItems.length, offset: 0, limit: 100 },
  "system/updates": {
    enabled: true,
    current_version: version,
    latest_version: version,
    update_available: false,
    repo: "miramedia-app/miramedia",
    last_checked_at: ago(15),
    last_success_at: ago(15),
    release_notes: null,
    release_url: null,
    published_at: null,
  },
  "diagnostics/database": {
    generated_at: ago(1),
    host: "db",
    port: 5432,
    name: "miramedia",
    user: "miramedia",
    server_version: "17.6",
    size_bytes: 58720256,
    max_connections: 100,
    started_at: ago(2600),
    connections: [
      { state: "active", count: 1 },
      { state: "idle", count: 3 },
    ],
    pools: [
      { name: "request", status: "Online", size: 5, checked_out: 1, overflow: 0 },
      { name: "background", status: "Online", size: 3, checked_out: 0, overflow: 0 },
    ],
    largest_tables: ["episode", "movie", "show"].map((title, i) => ({
      name: title,
      total_bytes: 163840 * (3 - i),
      table_bytes: 131072 * (3 - i),
      index_bytes: 32768 * (3 - i),
      estimated_rows: [44, 4, 3][i],
    })),
  },
  "diagnostics/storage": {
    generated_at: ago(0),
    integrity_check_enabled: true,
    integrity_check_interval_hours: 168,
    freshness_note: "",
    missing_checked_at: ago(200),
    counts: {
      imported: 6,
      healthy: 5,
      unknown: 0,
      corrupt: 0,
      orphaned: 0,
      pending: 0,
      missing: 1,
    },
    libraries: [
      { name: "Serials", kind: "show", path: "/shows/serials", ok: true, error: null },
      { name: "Silent cinema", kind: "movie", path: "/movies/silent", ok: true, error: null },
    ],
    unconfigured_library_names: [],
    volumes: [
      {
        label: "Library",
        path: "/media",
        total_bytes: 100 * GB,
        used_bytes: 32 * GB,
        free_bytes: 68 * GB,
        error: null,
      },
    ],
  },
  "diagnostics/storage/files": {
    total: 6,
    items: [missingFile, ...files],
    offset: 0,
    limit: 50,
    next_offset: null,
  },
  [`diagnostics/storage/files/movie/${missingFile.file_id}`]: missingFile,
  "encode/previews": { items: [encodePreview], total: 1, offset: 0, limit: 20 },
  [`encode/previews/${encodePreview.preview_id}`]: encodePreview,
  [`encode/previews/${encodePreview.preview_id}/items`]: {
    preview_id: encodePreview.preview_id,
    items: encodePreviewItems,
    total: encodePreviewItems.length,
    offset: 0,
    limit: 50,
  },
  "indexers/sites": [
    "Archive",
    "Serials",
    "Silent cinema",
    "Short films",
    "internetarchive",
    "therarbg",
  ].map((name, i) => ({
    id: id(3000 + i),
    name,
    site_type: i >= 4 ? "native" : "torznab",
    url:
      i === 4
        ? "https://archive.org"
        : i === 5
          ? "https://therarbg.to"
          : "https://" + name.toLowerCase().replace(" ", "-") + ".example.org",
    available_urls: [],
    mirrors: [],
    api_key: "",
    supports_tv: i < 2,
    supports_movies: i !== 1,
    cloudflare_protected: false,
    enabled: true,
    is_preloaded: i >= 4,
    priority: i * 10 + 10,
    health: [
      {
        operation: "search",
        consecutive_failures: i === 1 ? 2 : 0,
        last_reason: i === 1 ? "review" : i === 2 ? "empty" : "results",
        next_allowed_at: null,
        last_valid_at: ago(120),
        last_empty_at: ago(380),
        last_test_success_at: ago(240),
        first_failure_at: i === 1 ? ago(30) : null,
        mismatch_count: i === 1 ? 2 : 0,
        baseline: {
          container: i >= 4 ? "results" : "rss",
          response: i >= 4 ? "json" : "xml",
          rows: 8,
          accepted: 8,
          status: "valid",
          parser_revision: 1,
        },
        report: {
          container: i >= 4 ? "results" : "rss",
          response: i >= 4 ? "json" : "xml",
          rows: i === 2 ? 0 : 5,
          accepted: i === 0 || i >= 3 ? 5 : 0,
          status: i === 1 ? "review" : i === 2 ? "empty" : "valid",
          missing: i === 1 ? ["size"] : [],
        },
      },
    ],
    last_success_at: ago(120),
    last_test_status: "ok",
    last_test_at: ago(120),
    created_at: ago(3000),
    updated_at: ago(120),
  })),
  "saved-views": [
    { id: id(2650), name: "Comedies of the 1920s", query: "f=genre%3AComedy%26decade%3A1920" },
    { id: id(2651), name: "Not watched yet", query: "f=watched%3Aunwatched" },
    { id: id(2652), name: "Oldest first", query: "s=year-asc" },
  ],
  "users/me/calendar-feed-tokens": [
    {
      id: id(2600),
      name: "Phone",
      preview: "K9d2",
      created_at: ago(9000),
      last_used_at: ago(40),
      expires_at: null,
    },
  ],
  "watchlists/upcoming": {
    window_start: "1914-12-27",
    window_end: "1915-01-26",
    truncated: false,
    items: [0, 1, 2, 3, 4].map((i) => ({
      id: id(100 + i),
      date: new Date(Date.UTC(1914, 11, 28 + 7 * i)).toISOString().slice(0, 10),
      media_type: "episode",
      show_id: elaine.id,
      poster_id: elaine.id,
      show_name: elaine.name,
      season_number: 1,
      episode_number: i + 1,
      title: elaine.name + " S01E0" + (i + 1),
      air_time: null,
      downloaded: false,
    })),
  },
  "shows/facets": {
    libraries: ["Serials"],
    genres: ["Action", "Adventure", "Mystery"],
    decades: [1910],
  },
  "movies/facets": {
    libraries: ["Silent cinema"],
    genres: ["Western", "Comedy", "Adventure"],
    decades: [1900, 1920],
  },
  "auth/metadata": {
    oauth_providers: ["OpenID"],
    password_login: true,
    password_reset: true,
    allow_registration: false,
  },
  "auth/setup": { setup_required: false },
  "torrents/blocks/sources": {
    window_days: 7,
    sources: [{ source: "Archive", failures: 1, selected: 8 }],
    blocks: [
      {
        info_hash: "2".padStart(40, "0"),
        observed_on: ["Archive", "Film catalog"],
        selected_from: ["Archive"],
      },
    ],
  },
  "torrents/blocks": [
    ["The General (1926) 480p", "user_blocked"],
    ["The Lost World (1925) 720p", "no_video_files"],
    ["The Circus (1928) 720p", "user_blocked"],
  ].map(([title, reason], i) => ({
    title,
    reason,
    info_hash: String(i + 1).padStart(40, "0"),
    blocked_at: ago(1800 + i * 120),
  })),
  "imports/ignored": [
    "/movies/silent/Trailers",
    "/shows/serials/Extras",
    "/movies/silent/Outtakes",
  ].map((path, i) => ({ id: id(3010 + i), path, created_at: ago(730 + i * 180) })),
  "diagnostics/recovery": {
    generated_at: "2026-10-01T18:00:00Z",
    app_version: version,
    database_revision: recoveryRevision,
    app_revision: recoveryRevision,
    components: [
      { name: "Database", path: "db/miramedia", need: "required" },
      { name: "Configuration", path: "/app/config/config.toml", need: "required" },
      { name: "Shows", path: "/data/shows", need: "own_backup" },
      { name: "Movies", path: "/data/movies", need: "own_backup" },
      { name: "Downloads that are not finished", path: "/data/torrents", need: "optional" },
      { name: "Pictures", path: "/data/images", need: "optional" },
    ],
    secrets: ["auth.token_secret"],
  },
  "diagnostics/notifications": {
    status: "ok",
    native_inbox_records_external_delivery: false,
    stale_after_seconds: 900,
    db_now: ago(0),
    settings_revision: 1,
    reader_revision: 1,
    reader_aligned: true,
    providers: ["email", "gotify", "ntfy", "pushover", "webhook"].map((provider_id, i) => ({
      provider_id,
      configuration: i ? "disabled" : "configured",
      delivery: i ? "unknown" : "success",
      attempted: !i,
      stored_outcome: i ? null : "success",
      observed_at: i ? null : ago(4),
      age_seconds: i ? null : 240,
      error_class: null,
      attempt_revision: i ? null : 1,
      revision_matches: i ? null : true,
    })),
    suppression: { state: "suppressed", observed_at: ago(2), age_seconds: 120 },
  },
  "users/me/trakt": { status: "none", connected_at: null },
  "viewing-sync/runs": [
    {
      id: id(1200),
      connector: "jellyfin",
      started_at: ago(3),
      finished_at: ago(2),
      status: "success",
      metrics: {
        users_mapped: 2,
        users_seen: 2,
        items_seen: 4,
        unique_matches: 3,
        quarantine_count: 1,
        proposed_progress_upserts: 1,
        proposed_watched_sets: 1,
        applied: 1,
        pushed: 2,
      },
      error_redacted: null,
    },
  ],
  "viewing-sync/proposals": [
    [train.name, users[1], "upsert_progress", ago(2)],
    [circus.name, users[2], "set_derived_watched", null],
    [world.name, users[1], "skip_local_newer", null],
  ].map(([title, user, action, applied_at], i) => ({
    id: id(1210 + i),
    created_at: ago(2),
    connector_user_id: user.id,
    user_email: user.email,
    title,
    action,
    reason: null,
    position_ms: 260_000,
    duration_ms: 700_000,
    remote_at: ago(60 * (i + 1)),
    applied_at,
  })),
  "viewing-sync/quarantine": [],
  "viewing-sync/jellyfin-users": users.slice(1, 3).map((u) => ({ id: u.id, name: u.email })),
  "diagnostics/scheduler": {
    generated_at: ago(0),
    tasks: [
      "auto_download_missing_episodes",
      "auto_download_missing_movies",
      "detect_finished_downloads",
      "import_all_movie_torrents",
      "import_all_show_torrents",
      "jellyfin_viewing_state_dry_run",
      "observe_release_feeds",
    ].map((n, i) => ({
      task_name: "miramedia.scheduler:" + n + "_task",
      display_name: n.replaceAll("_", " "),
      broker: "background",
      cron: [
        "0 * * * *",
        "0 * * * *",
        "* * * * *",
        "*/5 * * * *",
        "*/5 * * * *",
        "*/15 * * * *",
        "*/15 * * * *",
      ][i],
      queued: 0,
    })),
    queue_background: 0,
    queue_interactive: 0,
    schedules_loaded: true,
    worker_health: {
      status: "ok",
      published: true,
      stale_after_seconds: 90,
      db_now: ago(0),
      workers: ["tasks", "encode", "preview"].map((role) => ({
        role,
        state: "healthy",
        owner_epoch: 1,
        observed_at: ago(0.2),
        age_seconds: 12,
        error_class: null,
        stop_reason: null,
      })),
    },
  },
};

export function apiRoutes(image) {
  const routes = { ...settingsRoutes(image), ...encodeRoutes() };
  for (const [path, body] of Object.entries(data)) {
    routes["GET /api/v1/" + path] = () => ({
      body,
      headers: Array.isArray(body) ? { "x-total-count": String(body.length) } : {},
    });
  }
  if (image === "request-movie.jpg") routes["GET /api/v1/users/me"] = () => ({ body: users[1] });
  if (image === "sign-up.png")
    routes["GET /api/v1/auth/metadata"] = () => ({
      body: { ...data["auth/metadata"], allow_registration: true },
    });
  if (image === "trakt.png") {
    routes["GET /api/v1/features"] = () => ({ body: { ...data.features, trakt: true } });
    routes["POST /api/v1/users/me/trakt/code"] = () => ({
      body: {
        device_code: "demo",
        user_code: "5055CC52",
        verification_url: "https://trakt.tv/activate",
        expires_in: 600,
        interval: 60,
      },
    });
  }
  if (image === "setup.png")
    routes["GET /api/v1/auth/setup"] = () => ({ body: { setup_required: true } });
  if (image === "continue-watching.jpg")
    routes["GET /api/v1/playback/continue"] = () => ({ body: progressRows });
  return {
    ...routes,
    "GET /api/v1/torrents/search/stream": () => ({
      contentType: "text/event-stream",
      body: stream,
    }),
    "GET /api/v1/torrents/search": () => ({ body: hits }),
    "POST /api/v1/torrents/acquisition-explanations": () => ({ body: explanation }),
    "POST /api/v1/torrents/acquisition-recovery/preview": () => ({
      body: {
        action: "retry_import",
        reason: "The original video is present. Retry the import without downloading it again.",
        revision: "a".repeat(64),
      },
    }),
    "POST /api/v1/torrents/acquisition-recovery/review": () => ({
      body: { review_id: id(4444), expires_at: "2026-10-01T18:05:00Z" },
    }),
    "PUT /api/v1/playback/progress": (r) => ({ body: r.postData() }),
    "POST /api/v1/auth/cookie/login": () => ({
      status: 400,
      body: { detail: "LOGIN_SECOND_FACTOR_REQUIRED" },
    }),
    "POST /api/v1/users/me/second-factor": () => ({
      body: {
        secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        uri: "otpauth://totp/MiraMedia%3Ademo%40film.test?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=MiraMedia&algorithm=SHA1&digits=6&period=30",
      },
    }),
    "POST /api/v1/users/me/calendar-feed-tokens": () => ({
      status: 201,
      body: {
        id: id(2601),
        name: "Laptop",
        preview: "dGm5",
        created_at: ago(0),
        last_used_at: null,
        expires_at: null,
        feed_path: "/api/v1/calendar/feed/mmcal_demo-only-0000000000000000dGm5.ics",
      },
    }),
    "POST /api/v1/seasons/files/batch": () => ({
      body: { results: { [id(70)]: seasonFiles }, errors: {} },
    }),
    "POST /api/v1/indexers/scoring/preview": () => ({
      body: {
        total: 500,
        breakdown: [
          {
            rule: "quality:1080p (Full HD)",
            matched: true,
            delta: 300,
            reason: "keywords=['1080p', '1080i'] priority_index=1 score_modifier=300",
          },
          {
            rule: "codec:H.264 (AVC)",
            matched: true,
            delta: 200,
            reason:
              "keywords=['h264', 'avc', 'x264', 'h.264', 'x.264'] priority_index=1 score_modifier=200",
          },
          ...[
            "title:avoid_cam",
            "title:avoid_exe",
            "quality:4K",
            "quality:720p",
            "quality:SD",
            "codec:H.265",
            "codec:AV1",
            "minimum_seeders",
            "maximum_seeders",
          ].map((rule) => ({ rule, matched: false, delta: 0, reason: "No match" })),
        ],
      },
    }),
  };
}
