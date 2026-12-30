# Offline parser and browser comparison

On 27 December 2026 UTC each reader used the five [invented cases](browser.json)
ten times. The native reader used Python 3.13.18 and selectolax 1.0.2.
The browser reader used [Playwright 1.66.1](https://github.com/microsoft/playwright/blob/main/LICENSE)
(Apache-2.0) and Chromium 161.0.8219.4 from the local Playwright install.
No browser binary or provider page is redistributed.
[Lightpanda](https://github.com/lightpanda-io/browser) was not installed.
No additional engine was downloaded or qualified.

| Case | Final IDs | Native median ms | Native peak bytes | Chromium median ms | Chromium peak JS bytes | Unexpected requests |
|---|---|---:|---:|---:|---:|---:|
| Deferred results | B | 0.465 | 1,955,403 | 60.38 | 2,692,592 | 0 |
| Navigation | B | 0.421 | 1,313,594 | 67.37 | 3,794,220 | 0 |
| Duplicate labels | B, D | 0.627 | 1,315,270 | 30.16 | 1,875,212 | 0 |
| Access challenge | None | 0.072 | 5,938 | 13.98 | 944,980 | 0 |
| Hidden input | B | 0.933 | 1,313,566 | 37.71 | 1,904,592 | 0 |

B is `bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb`. D is
`dddddddddddddddddddddddddddddddddddddddd`. Both readers matched all four
fields on all 50 rows per reader. Each title was `Open Movie` with 3 seeders
and 10 MiB. A challenge header stopped all ten reads for each reader.
The browser rejected the old reference to `cccccccccccccccccccccccccccccccccccccccc`
after navigation. Closing the page invalidated its handles. No result included
a hidden value. The browser used a fresh, empty context on every iteration.
No service workers, downloads, credential storage or network forwarding were
permitted.

## Method and limits

The native measurement covers validation and row parsing of the final markup
in [the contract test](../../../test_indexer_contracts.py). It does not execute
JavaScript or navigate. Peak memory is the maximum Python allocation reported
by `tracemalloc` per iteration. Native socket and DNS calls were refused.
The browser measurement covers mocked navigation and extraction. Peak memory
is the largest sampled `JSHeapUsedSize` after a read. These measurements omit
process startup and use different memory counters. Neither measures system RSS.

Run `uv run --python 3.13 --no-sync pytest tests/test_indexer_contracts.py` from
the repository root. In `web/`, run
`PLAYWRIGHT_STATIC_EXPORT=1 pnpm exec playwright test --project=chromium --workers=1 --reporter=json indexer-fixtures.spec.ts`.
Each case attaches a `controlled-read` measurement with the exact IDs.

Keep native parsing in production. Use the browser only to reproduce a change
on reviewed local examples. A screenshot cannot establish a release identity,
authorize a download or substitute for a provider-supported connection.
