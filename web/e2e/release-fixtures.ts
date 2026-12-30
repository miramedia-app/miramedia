import type { ApiHandler } from "./fixtures";

export const movieId = "10101010-1111-4444-8222-222222222222";

export const movieSearchRoutes: Record<string, ApiHandler> = {
  [`GET /api/v1/movies/${movieId}/detail-bundle`]: () => ({
    body: {
      movie: {
        id: movieId,
        name: "Sintel",
        overview: "",
        year: 2010,
        external_id: "sintel",
        metadata_provider: "native",
        skipped: false,
        downloaded: false,
        status: "wanted",
        library: "Default",
        torrents: [],
      },
      files: [],
      subtitles: [],
    },
  }),
  [`GET /api/v1/movies/${movieId}/torrents`]: () => ({ body: [] }),
  "GET /api/v1/movies/libraries": () => ({ body: [] }),
  "GET /api/v1/static/image/*": () => ({ status: 404, body: {} }),
  "GET /api/v1/system/settings": () => ({
    body: {
      indexers: {
        native: { enabled: true, release_catalog: true, catalog_file_names: true },
        quality_options: [],
        codec_options: [],
      },
    },
  }),
};
