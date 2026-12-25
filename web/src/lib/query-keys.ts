// Central query-key factories for @tanstack/react-query.
//
// Why a factory: ad-hoc string-array keys are easy to typo and impossible to
// refactor safely. Co-locating them here lets us write
// `qk.torrents.detail(id)` and get a typed `readonly ["torrents", string]`
// back, while `qk.torrents.all` continues to work as a broad-invalidation
// prefix (TanStack matches by prefix).
//
// Migration policy: existing call sites that already use hard-coded arrays
// are left untouched to keep the diff small. New code (and pages touched in
// the round-2 frontend refactor) should use this factory.

export const qk = {
  notifications: {
    all: ["notifications"] as const,
    list: () => ["notifications", "all"] as const,
    unreadCount: () => ["notifications", "unread-count"] as const,
    preferences: () => ["notifications", "preferences"] as const,
  },
  torrents: {
    all: ["torrents"] as const,
    list: (page?: number, pageSize?: number, query: object = {}) =>
      page !== undefined
        ? (["torrents", "list", page, pageSize, query] as const)
        : (["torrents", "list"] as const),
    detail: (id: string) => ["torrents", id] as const,
  },
  shows: {
    all: ["shows"] as const,
    list: () => ["shows", "list"] as const,
    detail: (id: string) => ["shows", id] as const,
  },
  movies: {
    all: ["movies"] as const,
    list: () => ["movies", "list"] as const,
    detail: (id: string) => ["movies", id] as const,
  },
  imports: {
    all: ["imports"] as const,
    // `q` is the trimmed search text (case preserved); "" when not searching.
    list: (tab?: string, page?: number, pageSize?: number, q = "") =>
      tab !== undefined
        ? (["imports", "list", tab, page, pageSize, q] as const)
        : (["imports", "list"] as const),
    searchAll: (tab: string) => ["imports", "search-all", tab] as const,
    counts: () => ["imports", "counts"] as const,
    scan: () => ["imports", "scan"] as const,
  },
  prune: {
    all: ["prune"] as const,
    preview: () => ["prune", "preview"] as const,
    runs: () => ["prune", "runs"] as const,
    recycleBin: () => ["prune", "recycle-bin"] as const,
    replaced: () => ["prune", "replaced"] as const,
  },
  viewingSync: {
    all: ["viewing-sync"] as const,
    runs: () => ["viewing-sync", "runs"] as const,
    // Not below `all`: a refresh of the results must not ask Jellyfin.
    users: () => ["viewing-sync-users"] as const,
    lists: () => ["viewing-sync", "list"] as const,
    list: (kind: string, page: number, pageSize: number) =>
      ["viewing-sync", "list", kind, page, pageSize] as const,
  },
  trakt: () => ["users", "me", "trakt"] as const,
  encode: {
    all: ["encode"] as const,
    list: (tab: string, page: number, pageSize: number) =>
      ["encode", "list", tab, page, pageSize] as const,
    status: () => ["encode", "status"] as const,
  },
  feeds: {
    all: ["feeds"] as const,
    overview: () => ["feeds", "overview"] as const,
    items: (params: {
      offset: number;
      limit: number;
      decision?: string;
      source_id?: string;
      q?: string;
    }) => ["feeds", "items", params] as const,
  },
  diagnostics: {
    encode: () => ["diagnostics", "encode"] as const,
    all: ["diagnostics"] as const,
    database: () => ["diagnostics", "database"] as const,
    scheduler: () => ["diagnostics", "scheduler"] as const,
    notifications: () => ["diagnostics", "notifications"] as const,
    blockedReleases: () => ["diagnostics", "blocked-releases"] as const,
    ignoredImports: () => ["diagnostics", "ignored-imports"] as const,
    storage: {
      summary: () => ["diagnostics", "storage"] as const,
      list: (params: {
        offset: number;
        limit: number;
        state?: string;
        mediaType?: string;
        q?: string;
      }) => ["diagnostics", "storage", "list", params] as const,
      detail: (mediaType: string, fileId: string) =>
        ["diagnostics", "storage", "detail", mediaType, fileId] as const,
    },
  },
} as const;
