#!/usr/bin/env python3
import argparse
import hashlib
import json
import re
import shutil
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from release_dates import classify_release_difference, release_choice, load_release_seed, apply_release_seed

from steam_lookup_state import wikidata_observation_kind
from steam_metadata import merge as merge_steam_metadata, current_observation, eligible as steam_metadata_eligible
from reviewed_editions import load_evidence, confirmed, exclude_metadata

DEFAULT_SOURCE = Path("site/data/games.json")
DEFAULT_SITE_ROOT = Path("site")
CATALOG_FILENAME = "catalog.json"
SEARCH_INDEX_FILENAME = "search-index.json"
HEALTH_FILENAME = "health.json"
METADATA_FILENAME = "metadata-enrichment.json"
TRANSLATIONS_FILENAME = "translations-fr.json"
DETAILS_DIRNAME = "games"
EXPECTED_MEDIA_VERSION = 7
EXPECTED_DETAILS_VERSION = 1
EXPECTED_METADATA_VERSION = 1
SEARCH_INDEX_VERSION = 1
SEARCH_PREFIX_MIN = 2
SEARCH_PREFIX_MAX = 6
SEARCH_GRAM_SIZE = 3
LIGHT_FIELDS = ("id", "title", "source_url", "image_url", "post_date", "genres", "repack_size")
SIZE_RE = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*(TB|TiB|GB|GiB|MB|MiB)", re.I)
SEARCH_CLEAN_RE = re.compile(r"[^a-z0-9]+")


def parse_args():
    parser = argparse.ArgumentParser(description="Build lightweight browser catalog + lazy per-game detail payloads.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--site-root", type=Path, default=DEFAULT_SITE_ROOT)
    parser.add_argument(
        "--metadata",
        type=Path,
        default=None,
        help="optional sanitized metadata snapshot; defaults beside the source catalog",
    )
    parser.add_argument("--translations", type=Path, default=None)
    return parser.parse_args()


def detail_filename(game_id):
    return f"{hashlib.sha256(str(game_id).encode('utf-8')).hexdigest()[:24]}.json"


def compact_dump(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def load_public_metadata(path):
    if not path.exists():
        return {}, None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("metadata_version") != EXPECTED_METADATA_VERSION:
        raise RuntimeError("public metadata snapshot has an unsupported version")
    games = payload.get("games")
    if not isinstance(games, dict):
        raise RuntimeError("public metadata snapshot must contain games: {}")
    if payload.get("count") != len(games):
        raise RuntimeError("public metadata snapshot count mismatch")
    cleaned = {
        str(game_id): value
        for game_id, value in games.items()
        if str(game_id).strip() and isinstance(value, dict)
    }
    return cleaned, payload.get("generated_at")


def load_public_translations(path):
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(payload, dict) or payload.get("translation_version") != 1
            or payload.get("language") != "fr" or not isinstance(payload.get("games"), dict)
            or payload.get("count") != len(payload["games"])):
        raise RuntimeError("invalid French translation snapshot")
    return payload["games"]


def verified_translation_entry(details, entry):
    """Include only translations matching the current source, keeping the runtime hash guard."""
    if not isinstance(entry, dict):
        return {}, 0
    def checked(source, candidate):
        if not isinstance(source, str) or not isinstance(candidate, dict):
            return None
        normalized = re.sub(r"\s+", " ", source).strip()
        text = candidate.get("text")
        digest = candidate.get("source_sha256")
        if (not normalized or not isinstance(text, str) or not text.strip()
                or digest != hashlib.sha256(normalized.encode("utf-8")).hexdigest()):
            return None
        return {"text": text.strip(), "source_sha256": digest}
    out = {}
    description = checked(details.get("description"), entry.get("description"))
    if description:
        out["description"] = description
    features = details.get("game_features")
    candidates = entry.get("game_features")
    if isinstance(features, list) and isinstance(candidates, dict):
        verified = {}
        for i, source in enumerate(features):
            item = checked(source, candidates.get(str(i)))
            if item:
                verified[str(i)] = item
        if verified:
            out["game_features"] = verified
    return out, int(bool(description)) + len(out.get("game_features", {}))


def parse_size_mb(value):
    if not value:
        return None
    matches = SIZE_RE.findall(str(value))
    if not matches:
        return None
    values = []
    for raw, unit in matches:
        number = float(raw.replace(",", "."))
        unit = unit.lower()
        if unit.startswith("t"):
            number *= 1024 * 1024
        elif unit.startswith("g"):
            number *= 1024
        values.append(number)
    return round(min(values), 2) if values else None


def year_from_date(value):
    match = re.match(r"^((?:19|20)\d{2})(?=$|[-T ])", str(value or ""))
    return int(match.group(1)) if match else None


def newest_iso(*values):
    valid = [str(value) for value in values if value]
    return max(valid) if valid else None


def normalize_search(value):
    decomposed = unicodedata.normalize("NFD", str(value or ""))
    asciiish = "".join(char for char in decomposed if not unicodedata.combining(char)).lower()
    return re.sub(r"\s+", " ", SEARCH_CLEAN_RE.sub(" ", asciiish)).strip()


def game_tags(game):
    value = game.get("genres", game.get("genre", []))
    if isinstance(value, list):
        raw = value
    else:
        raw = str(value or "").split(",")
    return [str(item).strip() for item in raw if str(item).strip()]


def metadata_tags(game):
    metadata = game.get("verified_metadata") if isinstance(game.get("verified_metadata"), dict) else {}
    value = metadata.get("genres") if isinstance(metadata.get("genres"), list) else []
    return [str(item).strip() for item in value if str(item).strip()]


def display_genre(value):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ""
    text = re.sub(r"\s+(?:video|computer)?\s*game$", "", text, flags=re.I).strip()
    aliases = {
        "grand strategy wargame": "Grand Strategy",
        "role-playing": "RPG",
        "role-playing video": "RPG",
        "real-time strategy": "Real-Time Strategy",
        "turn-based strategy": "Turn-Based Strategy",
        "first-person shooter": "First-Person Shooter",
        "third-person shooter": "Third-Person Shooter",
    }
    return aliases.get(text.lower(), text)


def search_tokens(game):
    metadata = game.get("verified_metadata") if isinstance(game.get("verified_metadata"), dict) else {}
    raw_tags = [*game_tags(game), *metadata_tags(game)]
    release_year = year_from_date(game.get("game_release_date", metadata.get("release_date")))
    text = normalize_search(
        " ".join(
            [
                str(game.get("title") or ""),
                str(metadata.get("canonical_title") or ""),
                str(metadata.get("developer") or ""),
                str(metadata.get("publisher") or ""),
                str(release_year or ""),
                *raw_tags,
                *(display_genre(tag) for tag in raw_tags),
            ]
        )
    )
    return list(dict.fromkeys(token for token in text.split(" ") if token))


def add_posting(index, key, ordinal):
    if not key:
        return
    bucket = index.setdefault(key, [])
    if not bucket or bucket[-1] != ordinal:
        bucket.append(ordinal)


def index_game(prefixes, grams, game, ordinal):
    for token in search_tokens(game):
        for length in range(SEARCH_PREFIX_MIN, min(SEARCH_PREFIX_MAX, len(token)) + 1):
            add_posting(prefixes, token[:length], ordinal)
        if len(token) >= SEARCH_GRAM_SIZE:
            seen = set()
            for offset in range(len(token) - SEARCH_GRAM_SIZE + 1):
                gram = token[offset : offset + SEARCH_GRAM_SIZE]
                if gram in seen:
                    continue
                seen.add(gram)
                add_posting(grams, gram, ordinal)


def main():
    args = parse_args()
    source_payload = json.loads(args.source.read_text(encoding="utf-8"))
    if not isinstance(source_payload, dict) or not isinstance(source_payload.get("games"), list):
        raise RuntimeError("source catalog must be an object with games: []")

    metadata_path = args.metadata or args.source.with_name(METADATA_FILENAME)
    public_metadata, metadata_generated_at = load_public_metadata(metadata_path)
    translations = load_public_translations(args.translations or args.source.with_name(TRANSLATIONS_FILENAME))
    steam_path=args.source.with_name("steam-ratings.json")
    steam_payload=json.loads(steam_path.read_text(encoding="utf-8")) if steam_path.exists() else {}
    if steam_payload and (steam_payload.get("rating_version")!=1 or not isinstance(steam_payload.get("games"),dict)):
        raise RuntimeError("invalid Steam snapshot")
    steam_rows=steam_payload.get("games",{})
    steam_generated_at=steam_payload.get("generated_at")
    seed,seed_generated_at=load_release_seed(args.source.with_name("steam-release-seed.json"))
    apply_release_seed(steam_rows,seed)
    edition_evidence=load_evidence(args.source.with_name("edition-evidence.json"))
    translation_sample = None

    data_dir = args.site_root / "data"
    details_dir = data_dir / DETAILS_DIRNAME
    catalog_path = data_dir / CATALOG_FILENAME
    search_index_path = data_dir / SEARCH_INDEX_FILENAME
    health_path = data_dir / HEALTH_FILENAME
    data_dir.mkdir(parents=True, exist_ok=True)
    if details_dir.exists():
        shutil.rmtree(details_dir)
    details_dir.mkdir(parents=True, exist_ok=True)

    catalog_games = []
    search_prefixes = {}
    search_grams = {}
    filenames = set()
    used_metadata_ids = set()
    stats = {
        "total_games": 0,
        "details_ready": 0,
        "with_description": 0,
        "with_gallery": 0,
        "with_gif": 0,
        "media_items": 0,
        "enrichment_pending": 0,
        "metadata_verified": 0,
        "metadata_steam_observed":0,
        "metadata_steam_eligible":0,
        "metadata_steam_deferred_identity":0,
        "metadata_wikidata_appid_disagreements":0,
        "metadata_wikidata_appid_missing":0,
        "metadata_wikidata_appid_multiple":0,
        "metadata_wikidata_appid_unclassified":0,
        "metadata_steam_enriched":0,
        "metadata_steam_only":0,
        "metadata_effective":0,
        "metadata_steam_fields":{},
        "metadata_excluded_edition":0,
        "release_dates_known": 0,
        "release_dates_steam": 0,
        "release_dates_conflicting": 0,
        "release_date_steam_also_wikidata":0,
        "release_date_conflict_buckets": {},
        "release_date_conflict_directions": {},
        "translation_games": 0,
        "translation_fields": 0,
    }

    for game in source_payload["games"]:
        game_id = str(game.get("id") or "").strip()
        title = str(game.get("title") or "").strip()
        if not game_id or not title:
            continue
        filename = detail_filename(game_id)
        if filename in filenames:
            raise RuntimeError(f"detail filename collision for {game_id}")
        filenames.add(filename)

        verified_metadata = public_metadata.get(game_id)
        if confirmed(game,steam_rows.get(game_id,{}),edition_evidence) and exclude_metadata(game,verified_metadata,edition_evidence):
            used_metadata_ids.add(game_id)
            verified_metadata=None
            stats["metadata_excluded_edition"]+=1
        detail_game = dict(game)
        release=release_choice(verified_metadata,steam_rows.get(game_id))
        detail_game.update(release)
        difference = classify_release_difference(release["wikidata_release_date"],
                                                 release["steam_release_date"])
        if difference:
            detail_game["release_date_difference"] = difference
            if release["steam_release_date"] in (verified_metadata or {}).get("release_dates",[]):
                detail_game["release_date_difference"]["steam_also_wikidata"]=True
                stats["release_date_steam_also_wikidata"]+=1
            for key, value in (("release_date_conflict_buckets", difference["bucket"]),
                               ("release_date_conflict_directions", difference["direction"])):
                if value is not None:
                    counts = stats[key]
                    counts[value] = counts.get(value, 0) + 1
        steam_row=steam_rows.get(game_id,{})
        appid=steam_row.get("steam_appid")
        detail_game.pop("verified_steam_appid",None)
        if (type(appid) is int and 0<appid<=4294967295 and steam_row.get("store_verified_at")
            and steam_row.get("status") in {"rated","pending","no_reviews","unavailable"}):
            detail_game["verified_steam_appid"]=appid
        if verified_metadata:
            used_metadata_ids.add(game_id)
        reviewed=confirmed(game,steam_row,edition_evidence)
        eligible=steam_metadata_eligible(game,steam_row,reviewed)
        stats["metadata_steam_eligible"]+=int(eligible)
        stats["metadata_steam_deferred_identity"]+=int(bool(steam_row.get("store_verified_at")) and not eligible)
        kind=wikidata_observation_kind(steam_row)
        if kind:
            stats["metadata_wikidata_appid_"+("disagreements" if kind=="conflict" else kind)]+=1
        stats["metadata_steam_observed"]+=int(current_observation(game,steam_row,reviewed) is not None)
        effective_metadata,steam_fields=merge_steam_metadata(game,verified_metadata,steam_row,reviewed)
        detail_game.pop("verified_metadata",None)
        if effective_metadata:
            detail_game["verified_metadata"]=effective_metadata
            stats["metadata_effective"]+=1
        if steam_fields:
            stats["metadata_steam_enriched"]+=1
            stats["metadata_steam_only"]+=int(not verified_metadata)
            for field in steam_fields:
                counts=stats["metadata_steam_fields"]
                counts[field]=counts.get(field,0)+1

        media = game.get("media") if isinstance(game.get("media"), list) else []
        details = game.get("details") if isinstance(game.get("details"), dict) else {}
        description = str(details.get("description") or "").strip()
        media_count = len(media)
        has_gif = any(isinstance(item, dict) and item.get("type") == "gif" and item.get("url") for item in media)
        details_ready = game.get("details_version") == EXPECTED_DETAILS_VERSION
        media_ready = game.get("media_version") == EXPECTED_MEDIA_VERSION
        pending = bool(game.get("source_url")) and not (details_ready and media_ready)

        detail_path = f"data/{DETAILS_DIRNAME}/{filename}"
        detail_game.pop("translations_fr", None)
        translated, field_count = verified_translation_entry(details, translations.get(game_id))
        if field_count:
            detail_game["translations_fr"] = translated
            stats["translation_games"] += 1
            stats["translation_fields"] += field_count
            if translation_sample is None:
                translation_sample = detail_path
        light = {key: game.get(key) for key in LIGHT_FIELDS if key in game}
        light.update({
            "id": game_id,
            "title": title,
            "detail_path": detail_path,
            "year": year_from_date(release["game_release_date"]),
            "size_mb": parse_size_mb(game.get("repack_size")),
            "details_ready": details_ready,
            "has_description": bool(description),
            "media_count": media_count,
            "has_gif": has_gif,
            "metadata_ready": bool(effective_metadata),
            "metadata_field_sources": (effective_metadata or {}).get("field_sources",{}),
            "canonical_title": effective_metadata.get("canonical_title") if effective_metadata else None,
            **release,
            "metadata_genres": effective_metadata.get("genres", []) if effective_metadata else [],
            "metadata_developer": effective_metadata.get("developer") if effective_metadata else None,
            "metadata_publisher": effective_metadata.get("publisher") if effective_metadata else None,
            "metadata_platforms": effective_metadata.get("platforms", []) if effective_metadata else [],
            "metadata_evidence_urls": effective_metadata.get("evidence_urls", [])[:2] if effective_metadata else [],
            "detail_updated_at": newest_iso(
                game.get("details_checked_at"),
                game.get("media_checked_at"),
                effective_metadata.get("checked_at") if effective_metadata else None,
            ),
        })
        ordinal = len(catalog_games)
        catalog_games.append(light)
        index_game(search_prefixes, search_grams, detail_game, ordinal)
        compact_dump(details_dir / filename, detail_game)

        stats["total_games"] += 1
        stats["details_ready"] += int(details_ready)
        stats["with_description"] += int(bool(description))
        stats["with_gallery"] += int(media_count > 0)
        stats["with_gif"] += int(has_gif)
        stats["media_items"] += media_count
        stats["enrichment_pending"] += int(pending)
        stats["metadata_verified"] += int(bool(verified_metadata))
        stats["release_dates_known"] += int(bool(release["game_release_date"]))
        stats["release_dates_steam"] += int(release["game_release_source"]=="steam")
        stats["release_dates_conflicting"] += int(release["game_release_conflict"])

    generated_at = source_payload.get("generated_at") or datetime.now(timezone.utc).isoformat()
    catalog_payload = {
        "catalog_version": source_payload.get("catalog_version"),
        "generated_at": generated_at,
        "metadata_generated_at": metadata_generated_at,
        "steam_generated_at": steam_generated_at,
        "steam_release_seed_generated_at": seed_generated_at,
        "count": len(catalog_games),
        "games": catalog_games,
    }
    compact_dump(catalog_path, catalog_payload)

    search_index_payload = {
        "search_index_version": SEARCH_INDEX_VERSION,
        "generated_at": generated_at,
        "metadata_generated_at": metadata_generated_at,
        "steam_generated_at": steam_generated_at,
        "steam_release_seed_generated_at": seed_generated_at,
        "count": len(catalog_games),
        "prefix_min": SEARCH_PREFIX_MIN,
        "prefix_max": SEARCH_PREFIX_MAX,
        "gram_size": SEARCH_GRAM_SIZE,
        "prefixes": search_prefixes,
        "grams": search_grams,
    }
    compact_dump(search_index_path, search_index_payload)

    total = max(1, stats["total_games"])
    health_payload = {
        "generated_at": generated_at,
        "metadata_generated_at": metadata_generated_at,
        "steam_generated_at": steam_generated_at,
        "steam_release_seed_generated_at": seed_generated_at,
        **stats,
        "translation_sample_path": translation_sample,
        "metadata_snapshot_count": len(public_metadata),
        "metadata_unmatched": len(public_metadata) - len(used_metadata_ids),
        "coverage": {
            "details": round(stats["details_ready"] * 100 / total, 1),
            "descriptions": round(stats["with_description"] * 100 / total, 1),
            "galleries": round(stats["with_gallery"] * 100 / total, 1),
            "gifs": round(stats["with_gif"] * 100 / total, 1),
            "metadata": round(stats["metadata_verified"] * 100 / total, 1),
            "metadata_effective":round(stats["metadata_effective"]*100/total,1),
        },
        "expected_versions": {
            "details": EXPECTED_DETAILS_VERSION,
            "media": EXPECTED_MEDIA_VERSION,
            "metadata": EXPECTED_METADATA_VERSION,
        },
    }
    compact_dump(health_path, health_payload)

    source_bytes = args.source.stat().st_size
    catalog_bytes = catalog_path.stat().st_size
    search_bytes = search_index_path.stat().st_size
    ratio = (catalog_bytes / source_bytes) if source_bytes else 0
    print(
        f"site data built: {len(catalog_games)} games; "
        f"catalog={catalog_bytes / 1024:.1f} KiB; search-index={search_bytes / 1024:.1f} KiB; "
        f"source={source_bytes / 1024:.1f} KiB; ratio={ratio:.3f}"
    )
    print(
        "catalog health: "
        f"descriptions={stats['with_description']}/{stats['total_games']}; "
        f"galleries={stats['with_gallery']}/{stats['total_games']}; "
        f"gifs={stats['with_gif']}/{stats['total_games']}; "
        f"metadata={stats['metadata_verified']}/{stats['total_games']}; "
        f"pending={stats['enrichment_pending']}"
    )


if __name__ == "__main__":
    main()
