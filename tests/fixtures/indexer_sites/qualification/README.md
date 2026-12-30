# Native site qualification

The local check on 27 December 2026 UTC used public metadata only. Each source
received the same titles. The client used one page, a 2 MB response limit,
no redirects, no retries and no credentials. No client added a release. No file
contents, swarm availability or rights outside the provider declarations were
verified. The counts describe this sample only.

## Movies

The live comparison used three existing public APIs. It did not include the
other 13 native sites, mirrors, servers behind a challenge or a NAS. The
baseline had 17 distinct matching hashes for *Sintel* (2010), four for
*Big Buck Bunny* (2008), 24 for *Night of the Living Dead* (1968) and none
for the invented miss in [the test cases](cases.json). Each candidate was
compared separately with that baseline. Matches require a usable v1 hash,
a positive size, a matching title and a matching year. TheRARBG also rejects
conflicting IMDb IDs. The Internet Archive client checks the license and
metadata for the item before returning it.

| Source | HTTP reads | Rows | Matched | Additional hashes | Unknown seeders in matches | Bytes | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| YTS | 4 | 15 | 4 | baseline | 0 | 19,099 | 423.5 | 1,194 |
| Knaben | 4 | 140 | 42 | baseline | 0 | 224,706 | 638 | 1,009 |
| TorrentsCSV | 4 | 23 | 8 | baseline | 0 | 5,886 | 664.5 | 1,567 |
| TheRARBG | 4 | 164 | 9 | 5 | 0 | 51,139 | 419.5 | 565 |
| Internet Archive | 7 | 45 | 3 | 3 | 3 | 75,882 | 1,402 | 1,916 |

All reads in the table returned HTTP 200. Latency covers one complete title
query, including metadata reads. With four queries, nearest-rank p95 is
the maximum. Peak process memory was 128,172,032 bytes. No media was fetched.
Automatic acquisition was off.

* [TheRARBG](https://github.com/Jackett/Jackett/blob/master/src/Jackett.Common/Definitions/therarbg.yml)
  added one *Sintel* hash and four 1968 movie hashes. It returned 14 conflicting
  IDs for similar titles in the 1968 search. None passed. None of 50 rows for
  *Big Buck Bunny* passed. Only movies qualify.
* [Internet Archive](https://archive.org/developers/search.html) added two
  *Sintel* hashes and one 1968 movie hash. The search size is the package size.
  The [item metadata](https://archive.org/metadata/BigBuckBunny_328) must
  identify one public Archive BitTorrent descriptor with the same hash, a
  supported video and an open license or public-domain declaration. A repeat
  with serial detail reads and stricter checks retained three matches on seven
  reads (40,377 bytes, median 813.5 ms, p95 2,659 ms). Only movies qualify.
* [BitSearch](https://bitsearch.eu/) returned 40 magnet anchors in paired
  desktop and mobile controls. The synthetic replay has 20 distinct hashes and
  13 matching releases. Control of the current domain was not independently
  verified. The old [SolidTorrents plugin](https://github.com/qbittorrent/search-plugins/blob/master/nova3/engines/solidtorrents.py)
  does not establish it. No registration.

## Anime

* [Anime Tosho](https://feed.animetosho.net/api/torznab?t=caps) advertises
  search, TV and movie modes. Four movie searches used *Namakura Gatana*
  (1917), *Urashima Tarou* (1918), *Sintel* and the same miss. Two of five
  rows passed title and year checks. Both hashes were present on Nyaa. This
  comparison also included YTS, Knaben, TorrentsCSV, nekoBT and Tokyo Toshokan.
  All four Anime Tosho queries returned HTTP 200. They used 15,494 bytes,
  with median 1,289.5 ms and p95 1,998 ms. Both matches had unknown seed counts.
  TV searches for *Caminandes* and [*Morevna*](https://morevnaproject.org/about/)
  were empty. No registration.
* [Bangumi Moe](https://github.com/Prowlarr/Indexers/blob/master/definitions/v11/bangumi-moe.yml)
  accepted a form POST with the single field `query`. Six open-film or
  series searches, including Japanese text, returned valid empty lists.
  The latest page contained 30 date-ordered records in video categories.
  Keyword accuracy and additional coverage remain unverified. No registration.

## Deferred sources

The negative cases model the earlier review. No new requests were sent to
these services. [TorLock](https://github.com/qbittorrent/search-plugins/blob/master/nova3/engines/torlock.py)
had 25 links and no verified title and year match.
[TorrentProject](https://github.com/qbittorrent/search-plugins/blob/master/nova3/engines/torrentproject.py)
had two HTTP 200 pages without usable results or a verified empty marker.
[TorrentByte](https://github.com/Prowlarr/Indexers/blob/master/definitions/v11/torrentbyte.yml)
returned a confirmed challenge. These three sites have no adapter.

The fixture files contain invented hashes and generated examples. They contain
no live release links, session data or captured search history. Run
`uv run --python 3.13 --no-sync pytest tests/test_indexer_site_qualification.py`
for the offline checks. Each registered site can be disabled independently.

## Offline comparison

The [12 test cases](cases.json) define a known set of hashes and the expected
additional hashes for each supported category. The test runs the original
16 native adapters on local responses. TorrentsCSV supplies the known hashes.
Each trial adds one adapter and runs the same query. The test checks positive
sizes, matching titles and years, season and episode terms and unique v1
hashes. It blocks network requests. These cases test parser and search
behavior. Only the smaller live sample above measures coverage.

| Adapter | Replay arguments | Expected releases |
|---|---|---:|
| TheRARBG | `--site therarbg --case movie` | 1 |
| Internet Archive | `--site internetarchive --case movie` | 1 |
| BitSearch | `--site bitsearch --case movie` | 1 |
| Anime Tosho | `--site animetosho --case tv` | 3 |
| Bangumi Moe | `--site bangumi --case tv` | 2 |

Run `uv run --python 3.13 --no-sync python scripts/indexer_replay.py` with one
pair of arguments from the table. The output must show `matched` and zero
network operations. Each replay has separate expected hashes in the script.
The Anime Tosho replay includes an invented hash for all three episodes.
The adapter test also covers a download URL with no reported hash.

## Review a parser change

Run `uv run --python 3.13 --no-sync python scripts/indexer_replay.py --site yts --case movie`.
The baseline for this synthetic movie is one release. Check the count, reason,
parser revision and zero network operations. The script accepts only named
fixtures. It checks each normalized hash and the fixture identity.

When you change the parser revision, add `--compare-revision` followed by
the new revision number. Keep the baseline fixture and run the old cases
again. A mismatch exits with code 1. A wrong case or invalid fixture exits
with code 2. If one known integer field can replace a missing YTS byte count
in all rows, the report includes a proposed regression test. Review that
test and reproduce the failure before editing the adapter. The command
does not install or run a proposed change.

The [controlled browser comparison](browser.md) records the memory, elapsed
time and identity checks for ten runs of each synthetic page. The
[release preview comparison](preview.md) measures how soon a saved match
and a live result appear with 1,000 and 25,000 records.
