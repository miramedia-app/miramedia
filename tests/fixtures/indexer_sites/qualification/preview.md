# Release preview measurements

## Method

A DB-free test used the orchestrator and generated releases from
[the preview tests](../../../test_release_preview.py) with Python 3.13.
Each run compared the same provider with the catalog off and on, in that order.
The provider waited 50 ms and returned one live release. The test measured
elapsed time from the start of the stream to the first chunk of each type.

The records were sorted by most recent observation. One in 100 belonged to
the selected movie. The fake session scanned the records until it had 200
matches or reached the end. The test used the real query builder, result
conversion, title and quality checks, ranking and preview grouping. It
replaced PostgreSQL, action persistence and catalog writes with local fakes.
The process made no provider requests. These measurements exclude network,
browser and PostgreSQL time.

## Results

Each series had one warm-up pair and 21 measured pairs per record count.
Times are median / 95th percentile in milliseconds. The second series also
recorded peak process memory. The process held all generated rows in memory.
The catalog has a separate disk budget.

| Series | Records | Candidates | First preview | First live with preview | First live with catalog off | Peak RSS |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 1,000 | 10 | 6.77 / 14.69 | 55.88 / 61.60 | 55.37 / 59.20 | — |
| 1 | 25,000 | 200 | 32.02 / 39.77 | 55.04 / 58.83 | 56.34 / 61.24 | — |
| 2 | 1,000 | 10 | 6.12 / 20.55 | 56.22 / 62.33 | 54.88 / 62.84 | 151.0 MiB |
| 2 | 25,000 | 200 | 33.76 / 64.79 | 59.66 / 74.66 | 57.01 / 64.78 | 196.1 MiB |

All 84 catalog runs returned a preview within the 150 ms budget. In series
2 at 25,000 records, the median live result took 2.65 ms longer with the
catalog enabled. Timings vary with concurrent CPU work. A separate
regression test holds the preview open until the client disconnects and
checks that the live result arrives while the preview is still pending.
The stream has no mandatory wait for the preview.

## Rollback

Disable **Local release catalog** in **Settings → Indexers** to stop reads
and intake. The normal cleanup job still removes old observations. Existing
live result IDs and downloads stay available. The [offline migration tests](../../../test_indexer_migration.py)
compile both SQL directions and check that the downgrade guards run before
the first table removal. Follow the shared migration safeguards before any
schema rollback.
