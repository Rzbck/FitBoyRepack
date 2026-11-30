# FitBoyRepack architecture

- site/index.html: static application shell, app.js and details.js entrypoints.
- site/assets/core: API/cache, locale and persistence; catalog: search, identity,
  card window and translation; library: wishlist. Root compatibility exports
  keep older module URLs functional. Layout/media entrypoints retain their paths.
- CSS: base.css, catalog.css, game-sheet.css in this order. Consolidation preserves
  the original cascade exactly; no speculative selector deduplication.
- tools: stable executable entrypoints for Actions and existing VPS units.
- tools/fitboy/catalog and metadata: shared backend helpers. Compatibility imports
  preserve older scripts. The media v4-v7 chain is active, not dead code.
- site/data: source snapshots used by build; Pages receives generated lazy data.
- ops/fitboy: service definitions, backup and operational documentation.

Do not enable legacy ai-enrichment together with metadata-autodrain.
Do not move live SQLite databases or change production service paths during
source-only refactors. Git history retains removed obsolete assets.

## Health
fitboy-health.timer observes systemd timers/services, metadata and translation
queue counts, disk capacity, backup age and public GitHub Actions histories
every 15 minutes. Reports are local to /var/lib/fitboy/health/latest.json and
history.jsonl (672 observations). Warnings appear in the journal; no secrets,
automatic restarts, writes to application tables, or external dispatches.
Public API reads require no credential; failures are reported as unavailable.
Pages is event-driven, so its age alone is not considered an anomaly.

## Final stability
CI uses a pinned Playwright Chromium, retries only browser startup and retains
desktop/mobile and detail assertions. The coordinator reacts to trusted main
CI completions (even when a browser fails) and successful Pages deployments;
it runs its own selection tests before dispatch. GitHub event and cron limits
still apply. An independent VPS dispatch timer requires a separately authorized,
repository-scoped Actions write credential; existing publisher credentials are
not repurposed.
The monitor includes main push CI failures. With FITBOY_NTFY_URL configured,
two consecutive observations of an issue trigger a notification; identical
persistent issues are not repeated, and recovery is announced once.
External snapshots can be pulled via SSH using pull_external_backup.py, with
SHA-256 and SQLite validation before atomic publication. Run it from a separate
machine on a regular schedule; if that machine is off, the next run catches up.


### French translation quality
The existing Helsinki-NLP opus-mt-tc-big-en-fr model (CC BY 4.0,
https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-en-fr) runs locally
with INT8 CTranslate2. Translation quality rules are versioned separately
from the public storage schema; a metadata-only change does not discard an
accepted translation whose source hash is unchanged. New outputs use bounded
glossary protection, placeholder multiplicity, numeric and simple negation
checks. If a masked attempt is rejected, one unmasked attempt is validated
against the same rules. These checks are heuristic, not proof of semantic fidelity.
Up to six previous rejected fields per run are retried within the existing
24-field limit; a private SQLite marker prevents retrying the same source
indefinitely. A small source-anchored correction pass fixes confirmed legacy
terminology errors once per quality version. The Steam description link is
constructed only from verified app IDs; no localized Steam prose is imported
without a confirmed reuse grant.


### Structured Steam enrichment
The existing serialized Steam worker collects genres, developer, publisher
and supported desktop platforms alongside Store identity and release date.
Observations are bound to the exact catalog title, verified AppID and Store
name. Distinct-edition marker disagreements defer enrichment without removing
ratings. The reviewed-edition evidence can authorize explicitly reviewed matches.
Unused slots in the existing 25-item date backfill and the shared Store request
budget are reused; missing Wikidata records are prioritized among new metadata
observations. Metadata-only failures retain existing ratings and dates and defer
retries for seven days; successful observations are refreshed after 90 days.
The catalog fills missing fields only and records source per field. Wikidata
coverage and Steam-only/mixed coverage remain separate. Steam desktop platform
support is not a complete list of all platforms on which a game was released.
A changed Wikidata QID proposing another AppID cannot overwrite an existing
verified Steam identity; its candidate and observation date are retained
separately for review. This is an incremental guard, not proof that all legacy
Wikidata/Steam identities agree.


### Release-date provenance
The public metadata exporter also retains validated dates from the accepted
Wikidata candidate's stored release-date list, only when the QID and label
match the accepted record. No private raw candidate data is published.
The catalog keeps the selected date and separately identifies the Steam date;
a conflict can also be corroborated when Steam's exact date occurs among
the accepted Wikidata dates. This is not proof of early access versus 1.0
or platform-specific release semantics. Fiches display the two source
dates when they differ. Sorting and the selected release date are unchanged.
Reviewed identity evidence remains bound to the source title and verified
Store identity, including the Metro Exodus shared commercial listing.


### Fair Steam backfill and lookup cooldown
The shared 25-entry backfill budget reserves up to ten entries for structured
metadata, with fifteen available for dates when both queues are full.
Unused slots are reassigned; existing Store request caps still apply.
New observations for games without verified Wikidata metadata come first.
Explicit Store unavailability (negative app response or HTTP 400/404/410)
is shared by AppID across catalog rows and retried after seven days.
Transient provider/network errors retain existing behavior and are not
classified as permanent absence. Existing reviews and dates are not
discarded on unavailability. A changed AppID does not inherit the cooldown.
Wikidata AppID observations separately count missing claims, multiple claims
and a contradictory single claim. Legacy null observations are rechecked
rather than presumed absent. These diagnostics never replace a verified
Steam identity without further independent evidence.
