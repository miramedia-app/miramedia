"""Release scoring: rule evaluation, quality/codec gates, and the result pipeline."""

import logging
import re
from typing import Literal

from miramedia.config import MiraMediaConfig
from miramedia.indexers.config import CodecOption, QualityOption, ScoringRuleSet
from miramedia.indexers.query_text import (
    normalized_alias_names,
    normalized_name_variants,
    sanitize_search_query,
)
from miramedia.indexers.relevance import (
    is_search_query_relevant,
    is_title_relevant,
    is_year_relevant,
    looks_like_episode,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.scoring_observer import (
    GateStage,
    ScoringDecisionObserver,
)
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)


def _allow_mode(
    allowed: list[str] | None,
) -> Literal["default", "any", "whitelist"]:
    if allowed is None:
        return "default"
    if len(allowed) == 0:
        return "any"
    return "whitelist"


def _same_rank(left: IndexerQueryResult, right: IndexerQueryResult) -> bool:
    return not (left > right) and not (left < right)


def _record_rule(
    observer: ScoringDecisionObserver | None,
    occurrence: int | None,
    *,
    kind: Literal["title_rule", "flag_rule"],
    ruleset_name: str,
    rule_name: str,
    matched: bool,
    delta: int,
    skipped_reason: Literal["disabled"] | None,
) -> None:
    if observer is None or occurrence is None:
        return
    observer.record_rule(
        occurrence,
        kind=kind,
        ruleset_name=ruleset_name,
        rule_name=rule_name,
        matched=matched,
        delta=delta,
        skipped_reason=skipped_reason,
    )


def _record_option(
    observer: ScoringDecisionObserver | None,
    occurrence: int | None,
    *,
    kind: Literal["quality", "codec"],
    name: str | None,
    matched: bool,
    delta: int,
    dropped: bool,
    allow_mode: Literal["default", "any", "whitelist"],
) -> None:
    if observer is None or occurrence is None:
        return
    observer.record_option(
        occurrence,
        kind=kind,
        name=name,
        matched=matched,
        delta=delta,
        dropped=dropped,
        allow_mode=allow_mode,
    )


def _record_quality_rejection(
    observer: ScoringDecisionObserver | None,
    occurrence: int | None,
    final_score: int,
) -> None:
    if observer is None or occurrence is None:
        return
    observer.record_gate(
        occurrence,
        stage=GateStage.quality_codec,
        final_score=final_score,
    )


def _has_flag(wanted: list[str], flags: list[str]) -> bool:
    present = {flag.lower() for flag in flags}
    return any(flag.lower() in present for flag in wanted)


def evaluate_indexer_query_result(
    query_result: IndexerQueryResult,
    ruleset: ScoringRuleSet,
    *,
    observer: ScoringDecisionObserver | None = None,
    occurrence: int | None = None,
) -> tuple[IndexerQueryResult, bool]:
    title_rules = MiraMediaConfig().indexers.title_scoring_rules
    indexer_flag_rules = MiraMediaConfig().indexers.indexer_flag_scoring_rules
    for rule_name in ruleset.rule_names:
        for rule in title_rules:
            if rule.name != rule_name:
                continue
            if not rule.enabled:
                log.debug("Skipping disabled rule %s", rule.name)
                _record_rule(
                    observer,
                    occurrence,
                    kind="title_rule",
                    ruleset_name=ruleset.name,
                    rule_name=rule.name,
                    matched=False,
                    delta=0,
                    skipped_reason="disabled",
                )
                continue
            log.debug("Applying rule %s to %s", rule.name, query_result.title)
            matched = any(
                re.search(
                    rf"\b{re.escape(keyword)}\b",
                    query_result.title,
                    re.IGNORECASE,
                )
                for keyword in rule.keywords
            )
            if matched:
                log.debug(
                    "Rule %s with keywords %s matched for %s",
                    rule.name,
                    rule.keywords,
                    query_result.title,
                )
                query_result.score += rule.score_modifier
            else:
                log.debug(
                    "Rule %s with keywords %s did not match for %s",
                    rule.name,
                    rule.keywords,
                    query_result.title,
                )
            _record_rule(
                observer,
                occurrence,
                kind="title_rule",
                ruleset_name=ruleset.name,
                rule_name=rule.name,
                matched=matched,
                delta=rule.score_modifier if matched else 0,
                skipped_reason=None,
            )
        for rule in indexer_flag_rules:
            if rule.name != rule_name:
                continue
            if not rule.enabled:
                log.debug("Skipping disabled rule %s", rule.name)
                _record_rule(
                    observer,
                    occurrence,
                    kind="flag_rule",
                    ruleset_name=ruleset.name,
                    rule_name=rule.name,
                    matched=False,
                    delta=0,
                    skipped_reason="disabled",
                )
                continue
            log.debug("Applying rule %s to %s", rule.name, query_result.title)
            matched = _has_flag(rule.flags, query_result.flags)
            if matched:
                log.debug(
                    "Rule %s with flags %s matched for %s with flags %s",
                    rule.name,
                    rule.flags,
                    query_result.title,
                    query_result.flags,
                )
                query_result.score += rule.score_modifier
            else:
                log.debug(
                    "Rule %s with flags %s did not match for %s with flags %s",
                    rule.name,
                    rule.flags,
                    query_result.title,
                    query_result.flags,
                )
            _record_rule(
                observer,
                occurrence,
                kind="flag_rule",
                ruleset_name=ruleset.name,
                rule_name=rule.name,
                matched=matched,
                delta=rule.score_modifier if matched else 0,
                skipped_reason=None,
            )
    # passed=False does not drop the row. The batch runs every matching
    # ruleset, then applies the score floor once.
    if query_result.score < 0:
        return query_result, False

    return query_result, True


def _match_option(
    title: str, options: list[QualityOption] | list[CodecOption]
) -> QualityOption | CodecOption | None:
    """Return the first enabled option whose keywords match `title`. None if
    no enabled option matches. List order resolves ambiguity when a title
    matches multiple options.

    Keyword matching uses word-boundary regex to avoid substring false-positives
    (e.g. "av1" must not match "Lavinia").
    """
    enabled = [opt for opt in options if opt.enabled]
    for opt in enabled:
        for kw in opt.keywords:
            if re.search(rf"\b{re.escape(kw)}\b", title, re.IGNORECASE):
                return opt
    return None


def _apply_quality_codec_scoring(
    result: IndexerQueryResult,
    quality_allowed: list[str] | None,
    codec_allowed: list[str] | None,
    *,
    observer: ScoringDecisionObserver | None = None,
    occurrence: int | None = None,
) -> bool:
    """Apply quality + codec scoring. Return False if the result should be dropped.

    Tri-state semantics for ``quality_allowed`` / ``codec_allowed``:
      - ``None``: no per-media override — keep every enabled-matching result
        and add the matched option's ``score_modifier`` (the implicit global
        default is the quality/codec rules themselves).
      - ``[]``: "Any" — keep every enabled-matching result, add no
        quality/codec score so other rules drive ranking.
      - non-empty list: whitelist — drop results whose matched option is not
        in the list. Matched option's ``score_modifier`` is added.

    Drop conditions:
      - no enabled quality / codec option matches the title at all,
      - whitelist set and matched option not in it.
    """
    config = MiraMediaConfig().indexers
    quality_mode = _allow_mode(quality_allowed)
    codec_mode = _allow_mode(codec_allowed)

    q_opt = _match_option(result.title, config.quality_options)
    if q_opt is None:
        log.debug("Drop %r: no enabled quality option matched", result.title)
        _record_option(
            observer,
            occurrence,
            kind="quality",
            name=None,
            matched=False,
            delta=0,
            dropped=True,
            allow_mode=quality_mode,
        )
        _record_quality_rejection(observer, occurrence, result.score)
        return False
    if quality_allowed and q_opt.name not in quality_allowed:
        log.debug(
            "Drop %r: matched quality %r not in allowed %r",
            result.title,
            q_opt.name,
            quality_allowed,
        )
        _record_option(
            observer,
            occurrence,
            kind="quality",
            name=q_opt.name,
            matched=True,
            delta=0,
            dropped=True,
            allow_mode=quality_mode,
        )
        _record_quality_rejection(observer, occurrence, result.score)
        return False
    # None or non-empty list → add score_modifier. Empty list → neutralize.
    quality_delta = 0
    if quality_allowed is None or quality_allowed:
        quality_delta = q_opt.score_modifier
        result.score += quality_delta
    _record_option(
        observer,
        occurrence,
        kind="quality",
        name=q_opt.name,
        matched=True,
        delta=quality_delta,
        dropped=False,
        allow_mode=quality_mode,
    )

    c_opt = _match_option(result.title, config.codec_options)
    if c_opt is None:
        log.debug("Drop %r: no enabled codec option matched", result.title)
        _record_option(
            observer,
            occurrence,
            kind="codec",
            name=None,
            matched=False,
            delta=0,
            dropped=True,
            allow_mode=codec_mode,
        )
        _record_quality_rejection(observer, occurrence, result.score)
        return False
    if codec_allowed and c_opt.name not in codec_allowed:
        log.debug(
            "Drop %r: matched codec %r not in allowed %r",
            result.title,
            c_opt.name,
            codec_allowed,
        )
        _record_option(
            observer,
            occurrence,
            kind="codec",
            name=c_opt.name,
            matched=True,
            delta=0,
            dropped=True,
            allow_mode=codec_mode,
        )
        _record_quality_rejection(observer, occurrence, result.score)
        return False
    codec_delta = 0
    if codec_allowed is None or codec_allowed:
        codec_delta = c_opt.score_modifier
        result.score += codec_delta
    _record_option(
        observer,
        occurrence,
        kind="codec",
        name=c_opt.name,
        matched=True,
        delta=codec_delta,
        dropped=False,
        allow_mode=codec_mode,
    )

    return True


def _apply_language_and_recency_scoring(
    result: IndexerQueryResult,
    *,
    observer: ScoringDecisionObserver | None = None,
    occurrence: int | None = None,
) -> None:
    config = MiraMediaConfig().indexers
    title_lower = result.title.lower()

    if config.rejected_languages:
        matched_language = next(
            (
                lang
                for lang in config.rejected_languages
                if re.search(rf"\b{re.escape(lang)}\b", title_lower)
            ),
            None,
        )
        if matched_language is not None:
            result.score -= 10000
        if observer is not None and occurrence is not None:
            observer.record_language(
                occurrence,
                kind="language_rejected",
                matched=matched_language is not None,
                delta=-10000 if matched_language is not None else 0,
                name=matched_language,
            )

    if config.preferred_languages:
        matched_language = next(
            (
                lang
                for lang in config.preferred_languages
                if re.search(rf"\b{re.escape(lang)}\b", title_lower)
            ),
            None,
        )
        if matched_language is not None:
            result.score += 100
        if observer is not None and occurrence is not None:
            observer.record_language(
                occurrence,
                kind="language_preferred",
                matched=matched_language is not None,
                delta=100 if matched_language is not None else 0,
                name=matched_language,
            )

    if config.recency_bonus > 0 and config.recency_decay_days > 0:
        bonus = 0
        if result.age is not None and result.age <= config.recency_decay_days:
            bonus = max(
                0,
                int(
                    config.recency_bonus * (1 - result.age / config.recency_decay_days)
                ),
            )
            result.score += bonus
        if observer is not None and occurrence is not None:
            observer.record_recency(
                occurrence,
                matched=bonus > 0,
                delta=bonus,
                age=result.age,
            )


def preview_score(
    title: str,
    *,
    flags: list[str] | None = None,
    seeders: int = 1,
    age_days: int = 0,
) -> dict:
    """Walk every scoring rule against a synthetic title and report the breakdown.

    Returns ``{total, breakdown[]}`` where each breakdown entry has ``rule``,
    ``matched``, ``delta``, ``reason``. Used by the settings page's "Scoring Preview"
    panel so users can see exactly why a torrent ranked the way it did.
    """
    cfg = MiraMediaConfig().indexers
    flags = flags or []
    title_lower = title.lower()
    breakdown: list[dict] = []
    total = 0

    def _record(rule_name: str, matched: bool, delta: int, reason: str) -> None:
        nonlocal total
        if matched and delta:
            total += delta
        breakdown.append(
            {
                "rule": rule_name,
                "matched": matched,
                "delta": delta if matched else 0,
                "reason": reason,
            }
        )

    # A rule only fires in the real pipeline when some ruleset lists it (see
    # evaluate_indexer_query_results). Preview has no media, so "referenced by
    # any ruleset" is the closest honest approximation — without this an
    # orphaned rule looks live here but silently does nothing on a real search.
    referenced_rule_names = {
        name for rs in cfg.scoring_rule_sets for name in rs.rule_names
    }

    for rule in cfg.title_scoring_rules:
        if not rule.enabled:
            _record(f"title:{rule.name}", False, rule.score_modifier, "disabled")
            continue
        if rule.name not in referenced_rule_names:
            _record(
                f"title:{rule.name}",
                False,
                rule.score_modifier,
                "not in any ruleset",
            )
            continue
        matched = any(
            re.search(rf"\b{re.escape(kw)}\b", title, re.IGNORECASE)
            for kw in rule.keywords
        )
        _record(
            f"title:{rule.name}",
            matched,
            rule.score_modifier,
            f"keywords={rule.keywords}",
        )

    for rule in cfg.indexer_flag_scoring_rules:
        if not rule.enabled:
            _record(f"flag:{rule.name}", False, rule.score_modifier, "disabled")
            continue
        if rule.name not in referenced_rule_names:
            _record(
                f"flag:{rule.name}",
                False,
                rule.score_modifier,
                "not in any ruleset",
            )
            continue
        matched = _has_flag(rule.flags, flags)
        _record(
            f"flag:{rule.name}",
            matched,
            rule.score_modifier,
            f"flags={rule.flags}",
        )

    # Quality options — only the first-by-list-order match contributes a score.
    q_enabled = [opt for opt in cfg.quality_options if opt.enabled]
    q_first_match: int | None = None
    for idx, opt in enumerate(q_enabled):
        matched = any(
            re.search(rf"\b{re.escape(kw)}\b", title, re.IGNORECASE)
            for kw in opt.keywords
        )
        if matched and q_first_match is None:
            q_first_match = idx
        _record(
            f"quality:{opt.name}",
            matched and q_first_match == idx,
            opt.score_modifier if (q_first_match == idx) else 0,
            f"keywords={opt.keywords} priority_index={idx} score_modifier={opt.score_modifier}",
        )
    for opt in cfg.quality_options:
        if not opt.enabled:
            _record(f"quality:{opt.name}", False, 0, "disabled")
    if q_first_match is None and q_enabled:
        _record(
            "quality:_none_matched",
            True,
            -10_000_000,
            "no enabled quality option matched title → result dropped",
        )

    c_enabled = [opt for opt in cfg.codec_options if opt.enabled]
    c_first_match: int | None = None
    for idx, opt in enumerate(c_enabled):
        matched = any(
            re.search(rf"\b{re.escape(kw)}\b", title, re.IGNORECASE)
            for kw in opt.keywords
        )
        if matched and c_first_match is None:
            c_first_match = idx
        _record(
            f"codec:{opt.name}",
            matched and c_first_match == idx,
            opt.score_modifier if (c_first_match == idx) else 0,
            f"keywords={opt.keywords} priority_index={idx} score_modifier={opt.score_modifier}",
        )
    for opt in cfg.codec_options:
        if not opt.enabled:
            _record(f"codec:{opt.name}", False, 0, "disabled")
    if c_first_match is None and c_enabled:
        _record(
            "codec:_none_matched",
            True,
            -10_000_000,
            "no enabled codec option matched title → result dropped",
        )

    if cfg.rejected_languages:
        hit_lang = next(
            (
                lang
                for lang in cfg.rejected_languages
                if re.search(rf"\b{re.escape(lang)}\b", title_lower)
            ),
            None,
        )
        _record(
            "language:rejected",
            hit_lang is not None,
            -10000,
            f"matched={hit_lang!r} from {cfg.rejected_languages}"
            if hit_lang
            else "no match",
        )

    if cfg.preferred_languages:
        hit_lang = next(
            (
                lang
                for lang in cfg.preferred_languages
                if re.search(rf"\b{re.escape(lang)}\b", title_lower)
            ),
            None,
        )
        _record(
            "language:preferred",
            hit_lang is not None,
            100,
            f"matched={hit_lang!r} from {cfg.preferred_languages}"
            if hit_lang
            else "no match",
        )

    if cfg.recency_bonus > 0 and cfg.recency_decay_days > 0:
        in_window = age_days <= cfg.recency_decay_days
        bonus = (
            max(0, int(cfg.recency_bonus * (1 - age_days / cfg.recency_decay_days)))
            if in_window
            else 0
        )
        _record(
            "recency",
            in_window and bonus > 0,
            bonus,
            f"age_days={age_days} decay={cfg.recency_decay_days} bonus_max={cfg.recency_bonus}",
        )

    rejected = bool(cfg.minimum_seeders) and seeders < cfg.minimum_seeders
    _record(
        "minimum_seeders",
        rejected,
        -10_000_000 if rejected else 0,
        f"seeders={seeders} minimum={cfg.minimum_seeders}",
    )

    rejected_max = bool(cfg.maximum_seeders) and seeders > cfg.maximum_seeders
    _record(
        "maximum_seeders",
        rejected_max,
        -10_000_000 if rejected_max else 0,
        f"seeders={seeders} maximum={cfg.maximum_seeders}",
    )

    return {"total": total, "breakdown": breakdown}


def evaluate_indexer_query_results(  # noqa: C901
    query_results: list[IndexerQueryResult],
    media: Show | Movie,
    is_tv: bool,
    quality_allowed: list[str] | None = None,
    codec_allowed: list[str] | None = None,
    query_override: str | None = None,
    *,
    observer: ScoringDecisionObserver | None = None,
) -> list[IndexerQueryResult]:
    """Score indexer rows for one show or movie.

    ``observer`` records an evaluator-only trace. It does not change which
    rows are returned, their scores, or their order. Rows that never reach
    this function, season/episode filters that run before it, and SSE filters
    that run after it are outside that trace. ``preview_score`` is unchanged
    and does not build the trace.
    """
    indexer_config = MiraMediaConfig().indexers
    scoring_rulesets: list[ScoringRuleSet] = indexer_config.scoring_rule_sets
    if observer is not None:
        # Display names only. Do not pass the candidate or its source URL.
        observer.bind(
            len(query_results),
            [
                (result.title, result.indexer)
                for result in query_results[: observer.max_candidates]
            ],
        )
        from miramedia.indexers.release_identity import public_btih

        for index, row in enumerate(query_results[: observer.max_candidates]):
            observer.record_identity(
                index,
                id_matched=row.id_matched,
                site_id=row.source_site_id,
                info_hash=public_btih(row.download_url) if row.source_site_id else None,
            )
    pending: list[tuple[int, IndexerQueryResult]] = list(enumerate(query_results))

    # Filter out torrents below minimum seeders threshold
    if indexer_config.minimum_seeders > 0:
        before_seed = len(pending)
        kept_seed: list[tuple[int, IndexerQueryResult]] = []
        for occurrence, result in pending:
            if result.usenet or (result.seeders or 0) >= indexer_config.minimum_seeders:
                kept_seed.append((occurrence, result))
            elif observer is not None:
                observer.record_gate(
                    occurrence,
                    stage=GateStage.minimum_seeders,
                    final_score=result.score,
                    seeders=result.seeders,
                    seeder_limit=indexer_config.minimum_seeders,
                )
        seed_filtered = before_seed - len(kept_seed)
        if seed_filtered:
            log.info(
                "Filtered %s/%s results below %s seeders",
                seed_filtered,
                before_seed,
                indexer_config.minimum_seeders,
            )
        pending = kept_seed

    # Filter out torrents above maximum seeders threshold
    if indexer_config.maximum_seeders > 0:
        before_max = len(pending)
        kept_max: list[tuple[int, IndexerQueryResult]] = []
        for occurrence, result in pending:
            if result.usenet or (result.seeders or 0) <= indexer_config.maximum_seeders:
                kept_max.append((occurrence, result))
            elif observer is not None:
                observer.record_gate(
                    occurrence,
                    stage=GateStage.maximum_seeders,
                    final_score=result.score,
                    seeders=result.seeders,
                    seeder_limit=indexer_config.maximum_seeders,
                )
        max_filtered = before_max - len(kept_max)
        if max_filtered:
            log.info(
                "Filtered %s/%s results above %s seeders",
                max_filtered,
                before_max,
                indexer_config.maximum_seeders,
            )
        pending = kept_max

    # Hard size gate (bytes -> MB)
    min_mb = indexer_config.min_size_mb
    max_mb = indexer_config.max_size_mb
    if min_mb > 0 or max_mb > 0:
        before_size = len(pending)
        kept_size: list[tuple[int, IndexerQueryResult]] = []
        for occurrence, result in pending:
            size_mb = result.size / (1024 * 1024) if result.size else 0
            if (min_mb > 0 and size_mb < min_mb) or (max_mb > 0 and size_mb > max_mb):
                if observer is not None:
                    observer.record_gate(
                        occurrence,
                        stage=GateStage.size_limits,
                        final_score=result.score,
                        size_bytes=result.size,
                        min_size_mb=min_mb,
                        max_size_mb=max_mb,
                    )
                continue
            kept_size.append((occurrence, result))
        size_filtered = before_size - len(kept_size)
        if size_filtered:
            log.info(
                "Filtered %s/%s results outside [%s,%s] MB",
                size_filtered,
                before_size,
                min_mb,
                max_mb,
            )
        pending = kept_size

    # Filter out results that don't match the requested title/query.
    before_count = len(pending)
    if query_override:
        kept_relevance: list[tuple[int, IndexerQueryResult]] = []
        for occurrence, result in pending:
            if is_search_query_relevant(result, query_override):
                kept_relevance.append((occurrence, result))
            elif observer is not None:
                observer.record_gate(
                    occurrence,
                    stage=GateStage.relevance,
                    final_score=result.score,
                )
        pending = kept_relevance
        relevance_label = query_override
    else:
        norm_name_variants = normalized_name_variants(media.name)
        norm_aliases = normalized_alias_names(media)
        kept_relevance = []
        for occurrence, result in pending:
            if result.id_matched or is_title_relevant(
                result.title, norm_name_variants, media.year, norm_aliases
            ):
                kept_relevance.append((occurrence, result))
            elif observer is not None:
                observer.record_gate(
                    occurrence,
                    stage=GateStage.relevance,
                    final_score=result.score,
                    id_matched=result.id_matched,
                )
        pending = kept_relevance
        relevance_label = media.name
    filtered = before_count - len(pending)
    if filtered:
        log.info(
            "Filtered %s/%s results not matching '%s'",
            filtered,
            before_count,
            relevance_label,
        )

    # Generic TV searches can return same-title movies/games. Custom queries
    # do not have the typed show/season lookup as a backstop, so require a TV
    # season/episode/series marker before scoring them. A query that explicitly
    # asks for a named special may legitimately have no numeric marker.
    if query_override and is_tv:
        before_tv = len(pending)
        query_requests_special = (
            "special" in sanitize_search_query(query_override).lower().split()
        )
        kept_tv: list[tuple[int, IndexerQueryResult]] = []
        for occurrence, result in pending:
            if looks_like_episode(result.title) or query_requests_special:
                kept_tv.append((occurrence, result))
            elif observer is not None:
                observer.record_gate(
                    occurrence,
                    stage=GateStage.tv_marker_custom_query,
                    final_score=result.score,
                    query_requests_special=False,
                )
        tv_filtered = before_tv - len(kept_tv)
        if tv_filtered:
            log.info(
                "Filtered %s/%s non-TV results for custom query '%s'",
                tv_filtered,
                before_tv,
                query_override,
            )
        pending = kept_tv

    # TV-marker gate (movies only): a release tagged with SxxEyy / season packs
    # (e.g. "Supergirl S05E12 ...") is a TV episode and must never be grabbed for
    # a same-named movie.
    if not is_tv:
        before_tv = len(pending)
        kept_movie_tv: list[tuple[int, IndexerQueryResult]] = []
        for occurrence, result in pending:
            if not looks_like_episode(result.title):
                kept_movie_tv.append((occurrence, result))
            elif observer is not None:
                observer.record_gate(
                    occurrence,
                    stage=GateStage.tv_marker_movie,
                    final_score=result.score,
                )
        tv_filtered = before_tv - len(kept_movie_tv)
        if tv_filtered:
            log.info(
                "Filtered %s/%s TV-episode results for movie '%s'",
                tv_filtered,
                before_tv,
                media.name,
            )
        pending = kept_movie_tv

    # Year gate (movies only): drop releases whose title states a wrong year so a
    # remake/older film (e.g. "Supergirl 1984") can't be picked for a different
    # year's movie ("Supergirl 2026"). TV release titles often carry per-episode
    # air years, so the gate is not applied to shows.
    media_year = media.year
    if not is_tv and media_year:
        before_year = len(pending)
        kept_year: list[tuple[int, IndexerQueryResult]] = []
        for occurrence, result in pending:
            if is_year_relevant(result.title, media_year):
                kept_year.append((occurrence, result))
            elif observer is not None:
                observer.record_gate(
                    occurrence,
                    stage=GateStage.year_movie,
                    final_score=result.score,
                    media_year=media_year,
                )
        year_filtered = before_year - len(kept_year)
        if year_filtered:
            log.info(
                "Filtered %s/%s results not matching year %s for '%s'",
                year_filtered,
                before_year,
                media_year,
                media.name,
            )
        pending = kept_year

    for ruleset in scoring_rulesets:
        if (
            (media.library in ruleset.libraries)
            or ("ALL_TV" in ruleset.libraries and is_tv)
            or ("ALL_MOVIES" in ruleset.libraries and not is_tv)
        ):
            log.debug(
                "Applying scoring ruleset %s for %s (%s) to %s results.",
                ruleset.name,
                media.name,
                media.year,
                len(pending),
            )
            for occurrence, result in pending:
                log.debug(
                    "Applying scoring ruleset %s for IndexerQueryResult %s for %s (%s)",
                    ruleset.name,
                    result.title,
                    media.name,
                    media.year,
                )
                if observer is not None:
                    observer.record_ruleset(occurrence, ruleset.name)
                # Ignore passed=False. A later ruleset can raise a negative score.
                evaluate_indexer_query_result(
                    query_result=result,
                    ruleset=ruleset,
                    observer=observer,
                    occurrence=occurrence,
                )

    q_allowed = list(quality_allowed) if quality_allowed is not None else None
    c_allowed = list(codec_allowed) if codec_allowed is not None else None
    kept_after_options: list[tuple[int, IndexerQueryResult]] = []
    for occurrence, result in pending:
        if _apply_quality_codec_scoring(
            result,
            q_allowed,
            c_allowed,
            observer=observer,
            occurrence=occurrence,
        ):
            _apply_language_and_recency_scoring(
                result,
                observer=observer,
                occurrence=occurrence,
            )
            kept_after_options.append((occurrence, result))
    pending = kept_after_options

    accepted: list[tuple[int, IndexerQueryResult]] = []
    for occurrence, result in pending:
        # 0 is a valid score: "Any" for quality and codec adds no points.
        if result.score >= 0:
            accepted.append((occurrence, result))
        elif observer is not None:
            observer.record_score_rejected(occurrence, final_score=result.score)
    accepted.sort(key=lambda item: item[1], reverse=True)
    if observer is not None:
        for position, (occurrence, result) in enumerate(accepted):
            if not observer.is_observed(occurrence):
                continue
            tied_with_count = sum(
                1
                for other_position, (_, other) in enumerate(accepted)
                if other_position != position and _same_rank(result, other)
            )
            observer.record_accepted(
                occurrence,
                rank=position + 1,
                final_score=result.score,
                tied_with_count=tied_with_count,
            )
    log.info("%s passed the scoring rulesets", len(accepted))
    return [result for _, result in accepted]
