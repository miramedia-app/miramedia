// Synthetic overrides for the existing browser fixtures. Never read instance settings here.
import {
  buildSettingsRead,
  createSettingsMockState,
  settingsApiRoutes,
} from "../../e2e/settings-fixtures.ts";
import { SECRET_MASK } from "../../src/lib/secret-mask.ts";

const demo = {
  misc: {
    image_directory: "/app/images",
    torrent_directory: "/data/torrents",
    incomplete_torrent_path: "/data/torrents/incomplete",
    completed_torrent_path: "",
    auto_download_interval_hours: 1,
    import_sweep_interval_minutes: 5,
    log_retention_days: 30,
    indexer_query_result_retention_days: 7,
    integrity_check_enabled: false,
    integrity_check_interval_hours: 168,
    show_libraries: [{ name: "Serials", path: "/shows/serials" }],
    movie_libraries: [{ name: "Silent cinema", path: "/movies/silent" }],
    frontend_url: "https://cinema.example.org",
    cors_urls: ["https://cinema.example.org"],
  },
  playback: { continue_watching: true },
  requests: {
    auto_approve_users: false,
    fulfill_interval_hours: 2,
    max_open_per_user: 100,
    native: { enabled: true },
    seerr: { enabled: false },
  },
  watchlists: {
    auto_remove_watched: false,
    max_lists_per_user: 0,
    max_items_per_list: 0,
    native: {
      enabled: true,
      custom_lists: true,
      watch_next: true,
      watch_next_include_specials: false,
      watch_next_include_unstarted: false,
      upcoming: true,
      upcoming_default_past_days: 0,
      upcoming_default_future_days: 30,
    },
  },
  torrents: {
    skip_unneeded_files: false,
    qbittorrent: {
      enabled: false,
      host: "http://qbittorrent",
      port: 8080,
      category_name: "MiraMedia",
      category_save_path: "/downloads/miramedia",
    },
    transmission: {
      enabled: false,
      https_enabled: true,
      host: "localhost",
      port: 9091,
      path: "/transmission/rpc",
    },
    sabnzbd: { enabled: false, host: "http://localhost", port: 8080, base_path: "/api" },
    native: { enabled: true, listen_port_start: 6881, max_download_rate: 0, max_upload_rate: 0 },
  },
  indexers: {
    timeout_seconds: 60,
    prowlarr: { enabled: false },
    jackett: { enabled: false },
    native: {
      enabled: true,
      max_concurrent_searches: 5,
      release_catalog: false,
      catalog_file_names: false,
    },
    quality_options: [
      { name: "4K (UHD)", score_modifier: 400, enabled: true },
      { name: "1080p (Full HD)", score_modifier: 300, enabled: true },
      { name: "720p (HD)", score_modifier: 200, enabled: true },
      { name: "SD", score_modifier: 100, enabled: true },
    ],
    codec_options: [
      { name: "H.265 (HEVC)", score_modifier: 300, enabled: true },
      { name: "H.264 (AVC)", score_modifier: 200, enabled: true },
      { name: "AV1", score_modifier: 100, enabled: true },
    ],
    title_scoring_rules: [
      { name: "avoid_cam", score_modifier: -10000, enabled: true },
      { name: "avoid_exe", score_modifier: -10000, enabled: true },
    ],
    indexer_flag_scoring_rules: [
      {
        name: "prefer_freeleech",
        flags: ["freeleech", "freeleech75"],
        score_modifier: 100,
        enabled: true,
      },
    ],
    scoring_rule_sets: [
      {
        name: "default",
        libraries: ["ALL_TV", "ALL_MOVIES"],
        rule_names: ["avoid_cam", "avoid_exe", "prefer_freeleech"],
      },
    ],
    min_seeders: 2,
    max_seeders: 0,
    min_size_mb: 0,
    max_size_mb: 0,
  },
  subtitles: {
    desired_languages: ["en"],
    native: {
      enabled: true,
      scan_interval_hours: 6,
      gestdown: { enabled: true },
      tvsubtitles: { enabled: true },
      yifysubtitles: { enabled: true },
      subsource: { enabled: false },
      subtitlecat: { enabled: true },
      subf2m: { enabled: true },
      isubtitles: { enabled: true },
      my_subs: { enabled: true },
      embeddedsubtitles: { enabled: true },
    },
    bazarr: { enabled: false },
  },
  updates: {
    enabled: true,
    repo: "miramedia-app/miramedia",
    check_interval_hours: 24,
    include_prereleases: false,
    cache_ttl_seconds: 3600,
    request_timeout_seconds: 10,
    notify_on_new_version: false,
    image_repository: "ghcr.io/miramedia-app/miramedia",
    image_tag: "latest",
  },
  metadata: {
    failure_backoff_hours: 6,
    native: { enabled: true },
    tmdb: { enabled: false },
    tvdb: { enabled: false },
  },
  cloudflare: {
    enabled: false,
    solver: "native",
    proxy: "",
    browser_path: "",
    cookie_ttl_seconds: 1800,
    impersonate_profile: "chrome131",
    warmup_on_startup: true,
    browser_launch_timeout_seconds: 240,
    page_load_timeout_seconds: 150,
    challenge_wait_seconds: 10,
    solve_timeout_seconds: 180,
    remote: { endpoint: "" },
    byparr: {},
    flaresolverr: {},
    browser_run: { account_id: "" },
    firecrawl: {},
  },
  imports: {
    provider_search_on_scan: true,
    provider_search_max_results: 5,
    auto_import_on_scan: false,
    auto_import_min_confidence: 0.9,
    auto_scan_enabled: false,
    auto_scan_interval_hours: 6,
  },
  auth: { session_lifetime: 86400 },
  encode: { native: { enabled: true } },
  prune: { expiry_enabled: true, watched_days: 90 },
  viewing_sync: {
    enabled: true,
    poll_interval_minutes: 60,
    apply_progress: true,
    apply_watched: false,
    push_plays: true,
    retention_days: 14,
    trakt: { client_id: "4f1c0de0a7b94c2f8b7e" },
    jellyfin: {
      server: "jellyfin",
      url: "http://jellyfin:8096",
      api_key: SECRET_MASK,
      user_map: {},
    },
  },
};

export function settingsRoutes(image) {
  const config = buildSettingsRead(demo);
  if (image === "url-prefix.png") config.misc.frontend_url += "/media";
  // Present this library as the initial installation without overridden badges.
  delete config.overrides;
  delete config.defaults;
  return settingsApiRoutes(createSettingsMockState({ ...config, defaults: config, overrides: {} }));
}
