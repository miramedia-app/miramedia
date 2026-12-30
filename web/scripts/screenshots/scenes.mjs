// One entry per file in content/screenshots. Use the route as it appears in src/app.
// "ready" is visible content from the fixture, not a timer or a loading indicator.
function shot(file, path, width, height, ready, options = {}) {
  return { file, path, width, height, ready, ...options };
}

const dashboard = "/dashboard";
const movie = "/dashboard/movies/[movieId]";
const account = "/dashboard/account/settings";
const logs = "/dashboard/system/logs";
const settings = "/dashboard/system/settings";
const status = "/dashboard/system/status";

const button = (page, name) => page.getByRole("button", { name, exact: true }).first();
const click = (name) => (page) => button(page, name).click();
const dialog = (page) => page.getByRole("dialog");
const dialogFrame = { focus: dialog, padding: 0 };
const card = (page, name) =>
  page
    .locator('[data-slot="card"]')
    .filter({ has: page.getByText(name, { exact: true }) })
    .last();

function login(file, route, ready, height = 660) {
  // Keep the desktop login artwork out of frame. Capture just the account card.
  return shot(file, route, 820, height, ready, {
    focus: (page) => page.locator('[data-slot="card"]').first(),
    padding: 24,
    scale: 1.35,
  });
}
function setting(file, tab, ready, height, options = {}) {
  return shot(file, settings, 1360, height, ready, { tab, ...options });
}
function panel(file, tab, ready, width, height) {
  return shot(file, status, width, height, ready, { tab });
}
function logEntry(file, message, height) {
  return shot(file, logs, 1480, height, "Copy", {
    async open(page) {
      const row = page.getByRole("row").filter({ hasText: message });
      await row.getByRole("button", { name: "Expand row" }).click();
    },
  });
}

async function play(page) {
  await click("Play")(page);
  const video = page.locator("video");
  await video.waitFor();
  await page.waitForFunction(() => document.querySelector("video")?.readyState >= 2);
  await video.evaluate((element) => {
    element.pause();
    element.currentTime = 2;
  });
  await page.waitForFunction(() => {
    const video = document.querySelector("video");
    return video?.currentTime === 2 && video.readyState >= 2 && !video.seeking;
  });
  await video.hover();
}

export const scenes = [
  shot("dashboard.jpg", dashboard, 1420, 1324, "The Lost World", { full: true }),
  shot("mobile-dashboard.jpg", dashboard, 390, 844, "Trending Movies", { full: true }),
  shot("continue-watching.jpg", dashboard, 1420, 801, "Continue Watching", {
    focus: (p) => p.getByRole("heading", { name: "Continue Watching" }).locator(".."),
  }),
  login("setup.png", "/login/setup", "Create administrator", 850),
  login("login.png", "/login", "Login with OpenID"),
  {
    ...login("login-code.png", "/login", "You can also use a recovery code."),
    async open(page) {
      await page.getByLabel("Email").fill("demo@film.test");
      await page.getByLabel("Password", { exact: true }).fill("demo-password");
      await click("Login")(page);
    },
  },
  login("sign-up.png", "/login/signup", "Create account", 850),
  shot("activation.png", "/login/verify", 820, 660, "Account Pending Activation", {
    focus: (p) => p.getByRole("heading", { name: "Account Pending Activation" }).locator(".."),
    padding: 24,
    scale: 1.35,
  }),
  login("forgot-password.png", "/login/forgot-password", "Send link"),
  login("reset-password.png", "/login/reset-password", "New reset link", 720),

  shot("account.png", account, 1360, 1080, "No API tokens yet."),
  shot(
    "notification-preferences.png",
    account,
    1360,
    1080,
    "Select the messages that go to your inbox.",
    {
      focus: (page) => card(page, "Notifications"),
    },
  ),
  shot("two-factor.png", account, 1360, 1080, "Turn on", {
    async open(page) {
      await click("Set up")(page);
      await card(page, "Two-factor authentication")
        .getByLabel("Current password")
        .fill("demo-password");
      await click("Continue")(page);
    },
    focus: (page) => card(page, "Two-factor authentication"),
  }),
  shot("sessions.png", account, 1360, 1080, "Safari on iPhone", {
    focus: (page) => card(page, "Active sessions"),
  }),
  shot("trakt.png", account, 1360, 1080, "Waiting for Trakt…", {
    open: click("Connect"),
    focus: (page) => card(page, "Trakt"),
  }),
  shot("account-menu.png", account, 1360, 840, "Light Mode", {
    open: (page) => page.getByRole("button", { name: /demo@film/ }).click(),
    focus: (page) => page.getByRole("menu"),
    scale: 2,
    padding: 0,
  }),
  shot("api-token.png", account, 1360, 1020, "Create API Token", {
    async open(page) {
      await click("Add Token")(page);
      await page.locator("#token-name").fill("Silent film catalog");
      await dialog(page)
        .getByRole("listitem")
        .filter({ hasText: "library:read" })
        .getByRole("checkbox")
        .check();
      await page.getByText("Create API Token", { exact: true }).click();
    },
    ...dialogFrame,
    scale: 1.5,
  }),
  shot(
    "notifications.png",
    "/dashboard/notifications",
    1340,
    565,
    "Request complete: The Circus (1928) is ready to watch.",
  ),

  shot("discover.jpg", "/dashboard/discover", 1340, 700, "The Phantom of the Opera", {
    open: (page) => page.getByRole("tab", { name: "Movies" }).click(),
  }),
  shot("shows.jpg", "/dashboard/shows", 1188, 750, "The Master Mystery"),
  shot("add-show.jpg", "/dashboard/shows/add", 1340, 568, "The Perils of Pauline"),
  shot("episodes.jpg", "/dashboard/shows/[showId]", 1360, 1228, "S01E14", {
    async open(page) {
      await click("Expand")(page);
      await page.getByTitle("Subtitles", { exact: true }).first().waitFor();
    },
  }),
  shot("movies.jpg", "/dashboard/movies", 1350, 695, "The Lost World"),
  shot("saved-views.jpg", "/dashboard/movies", 1350, 695, "The Lost World", {
    async open(page) {
      await click("Views")(page);
      await page.getByRole("menuitemradio", { name: "Not watched yet" }).waitFor();
    },
  }),
  shot("library-filters.jpg", "/dashboard/movies", 1350, 695, "Decade", {
    open: (page) => page.getByPlaceholder("Search or filter movies…").click(),
  }),
  shot("add-movie.jpg", "/dashboard/movies/add", 1340, 568, "The Phantom of the Opera"),
  shot("request-movie.jpg", "/dashboard/movies/add", 1220, 695, "Submit Request", {
    async open(page) {
      await click("Request")(page);
      await dialog(page).locator("textarea").fill("For our silent film night.");
      await dialog(page).getByText("Request Movie", { exact: true }).click();
    },
    focus: dialog,
    padding: 46,
    scale: 1.35,
  }),
  shot("movie.jpg", movie, 1360, 764, "No torrents for this movie.", {
    // The player is a separate lazy-loaded bundle.
    open: (page) => button(page, "Play").waitFor(),
  }),
  shot("movie-settings.png", movie, 1360, 900, "Movie Settings", {
    open: click("Settings"),
    ...dialogFrame,
  }),
  shot("player.jpg", movie, 1320, 890, "Download", { open: play, full: true }),
  shot("search.jpg", movie, 1400, 900, "Previously seen · 2 h ago · 2 sources", {
    async open(page) {
      await click("Search")(page);
      await button(dialog(page), "Search").click();
      await dialog(page)
        .getByText("The Great Train Robbery (1903) 720p H.264", { exact: true })
        .waitFor();
    },
    full: true,
  }),
  shot("release-recovery.png", movie, 1360, 850, "Confirm", {
    async open(page) {
      await click("Search")(page);
      await button(dialog(page), "Preview recovery").click();
      await button(dialog(page).last(), "Review").click();
    },
    focus: (page) => dialog(page).last(),
    padding: 0,
    scale: 1.5,
  }),
  shot("diagnose.png", movie, 1360, 930, "Run again", {
    async open(page) {
      await click("Search")(page);
      await button(dialog(page), "Diagnose").click();
    },
    focus: (page) => dialog(page).last(),
    padding: 0,
    scale: 1.5,
  }),

  shot("watchlists.jpg", "/dashboard/watchlists", 1340, 536, "Silent film night"),
  shot("add-to-watchlist.png", movie, 1360, 820, "Add to Watchlist", {
    open: click("Watchlists"),
    ...dialogFrame,
    scale: 1.5,
  }),
  shot("watchlist.jpg", "/dashboard/watchlists/[watchlistId]", 1340, 806, "The Lightning Raider"),
  shot("watch-next.jpg", "/dashboard/watchlists/watch-next", 1340, 654, "The Lightning Raider"),
  shot("upcoming.jpg", "/dashboard/watchlists/upcoming", 1360, 865, "S01E05", {
    time: "1914-12-27T18:00:00Z",
  }),
  shot("calendar-link.png", "/dashboard/watchlists/upcoming", 1360, 865, "S01E05", {
    time: "1914-12-27T18:00:00Z",
    async open(page) {
      await click("Calendar link")(page);
      await page.getByLabel("Name", { exact: true }).fill("Laptop");
      await click("New link")(page);
      await page.getByLabel("Link address").waitFor();
    },
    ...dialogFrame,
    scale: 1.5,
  }),
  shot("requests.png", "/dashboard/requests", 1456, 800, "The Perils of Pauline"),
  shot("downloads.png", "/dashboard/torrents", 1430, 664, "The Circus (1928)"),
  shot("add-torrent.png", "/dashboard/torrents", 1340, 735, "Parse", {
    open: (p) => p.getByTestId("add-torrent-trigger").click(),
    ...dialogFrame,
  }),
  shot("imports.png", "/dashboard/imports", 1430, 630, "The Circus (1928)"),
  shot("choose-destination.png", "/dashboard/imports", 1360, 850, "Choose destination", {
    open: (p) => p.getByTitle("Choose destination", { exact: true }).first().click(),
    ...dialogFrame,
    scale: 1.5,
  }),
  shot("encodes.png", "/dashboard/encodes", 1352, 720, "The Circus (1928)"),
  shot("users.png", "/dashboard/system/users", 1340, 565, "alex@film.test"),
  shot("edit-user.png", "/dashboard/system/users", 1340, 1100, "Edit User", {
    open: click("Edit"),
    ...dialogFrame,
    scale: 1.25,
  }),
  shot("indexers.png", "/dashboard/system/indexers", 1450, 742, "https://archive.example.org"),
  shot(
    "indexer-checks.png",
    "/dashboard/system/indexers",
    1450,
    850,
    "Expected RSS channel · Parser revision 1",
    {
      async open(page) {
        await click("Check details for Serials, Review")(page);
        await page.getByText("Compare responses", { exact: true }).click();
      },
      ...dialogFrame,
    },
  ),
  shot("logs.png", logs, 1540, 449, "feed_decision"),
  logEntry("quality-upgrades.png", "no better release", 610),

  panel("storage.png", "Storage", "The Circus", 1490, 1170),
  shot("storage-repair.png", status, 1490, 760, "Remove record", {
    tab: "Storage",
    open: (p) => p.getByText("The Phantom of the Opera", { exact: true }).click(),
    ...dialogFrame,
    scale: 1.5,
  }),
  panel("database.png", "Database", "Database size", 1400, 735),
  panel("scheduled-tasks.png", "Scheduled Tasks", "Every 15 minutes", 1550, 1160),
  panel("notification-delivery.png", "Notifications", "Suppressed", 1410, 692),
  panel("encode-status.png", "Encodes", "No recent failures.", 1410, 503),
  panel("release-feeds.png", "Release Feeds", "Public Domain Shorts Volume 4 720p", 1450, 860),
  panel("blocked-releases.png", "Blocked Releases", "Blocked by user", 1450, 500),
  panel("ignored-imports.png", "Ignored Imports", "Stop ignoring", 1450, 374),
  panel("recovery.png", "Recovery", "auth.token_secret", 1450, 860),

  setting("general.png", "General", "General Settings", 656),
  setting("url-prefix.png", "General", "Frontend URL", 780, {
    focus: (p) => card(p, "General Settings"),
  }),
  setting("cloudflare.png", "General", "Total request budget", 1100, {
    focus: (p) => card(p, "Cloudflare Bypass"),
  }),
  setting("updates.png", "Updates", "Update Status", 902),
  setting("metadata.png", "Metadata", "Metadata Settings", 946),
  setting("download-client.png", "Torrents", "Torrent Settings", 1000),
  setting("qbittorrent.png", "Torrents", "Category Save Path", 1170, {
    focus: (p) => card(p, "qBittorrent"),
  }),
  setting("transmission.png", "Torrents", "RPC Path", 1170, {
    focus: (p) => card(p, "Transmission"),
  }),
  setting("sabnzbd.png", "Torrents", "Base Path", 1170, { focus: (p) => card(p, "SABnzbd") }),
  setting("indexer-settings.png", "Indexers", "Indexer Settings", 748),
  setting("scores.png", "Scores", "Score Settings", 1011),
  setting("score-preview.png", "Scores", "Matched (2)", 920, {
    async open(page) {
      await page.locator("#preview-title").fill("The.Master.Mystery.1918.S01E01.1080p.H.264");
      await click("Preview score")(page);
    },
    focus: (p) => p.getByRole("heading", { name: "Score Preview" }).locator("../.."),
  }),
  setting("subtitles.png", "Subtitles", "Subtitle Settings", 1064),
  setting("import-settings.png", "Imports", "Import Settings", 948),
  setting("libraries.png", "Libraries", "Show Libraries", 862),
  setting("prune.png", "Libraries", "Watched more than 90 days ago", 880, {
    focus: (p) =>
      p
        .locator("section")
        .filter({ has: p.getByRole("heading", { name: "Preview", exact: true }) })
        .last(),
  }),
  setting("replaced-files.png", "Libraries", "Replaced Files", 880, {
    focus: (p) =>
      p
        .locator("section")
        .filter({ has: p.getByRole("heading", { name: "Replaced Files", exact: true }) })
        .last(),
  }),
  setting("playback.png", "Playback", "Playback Settings", 615),
  setting("encode-profile.png", "Encodes", "Encode Settings", 950),
  setting("encode-hardware.png", "Encodes", "Hardware Encodes", 1500, {
    focus: (p) => card(p, "Hardware Encodes"),
  }),
  setting("encode-preview.png", "Encodes", "Export CSV", 2150, {
    open: (p) =>
      p
        .getByRole("button", { name: /Show decision details/ })
        .first()
        .click(),
    focus: (p) => card(p, "Encode Preview"),
  }),
  setting("encode-preview-compare.png", "Encodes", "Select two stored reports.", 1010, {
    focus: (p) => card(p, "Compare Stored Reports"),
  }),
  setting("viewing-sync.png", "Viewing Sync", "Proposals", 1900),
  setting("watchlist-settings.png", "Watchlists", "Watchlist Settings", 936),
  setting("request-settings.png", "Requests", "Request Settings", 637),
  setting("notification-settings.png", "Notifications", "Notification Settings", 920),
  setting("notification-webhook.png", "Notifications", "Notification Settings", 1640, {
    focus: (p) => card(p, "Webhook"),
  }),
  setting("authentication.png", "Authentication", "Authentication Settings", 906),
];
