#!/usr/bin/env python3
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

import httpx

import enrich_media_v7 as v7

base = v7.base
MEDIA_VERSION = v7.MEDIA_VERSION
DETAILS_VERSION = base.DETAILS_VERSION
MAX_TOTAL_WORKERS = 24
DEFAULT_TOTAL_WORKERS = 20
DEFAULT_GROUPS = 4
# Empty outcomes are not complete, but repeated requests need a bounded retry delay.
EMPTY_RETRY_HOURS = 168


def has_public_content(game):
    details = game.get("details") if isinstance(game.get("details"), dict) else {}
    features = [value for key in ("game_features", "repack_features") for value in (details.get(key) if isinstance(details.get(key), list) else [])]
    return bool(
        str(details.get("description") or "").strip()
        or any(str(value or "").strip() for value in features)
        or (isinstance(game.get("media"), list) and game["media"])
    )


def retry_due(game, now):
    if has_public_content(game):
        return False
    last = game.get("enrichment_empty_checked_at") or game.get("details_checked_at") or game.get("media_checked_at")
    if not last:
        return True
    try:
        stamp = datetime.fromisoformat(str(last).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return now - stamp >= timedelta(hours=EMPTY_RETRY_HOURS)
    except (ValueError, TypeError):
        return True


def is_candidate(game, now, refresh=False):
    if not game.get("source_url"):
        return False
    return bool(
        refresh or game.get("media_version") != MEDIA_VERSION
        or game.get("details_version") != DETAILS_VERSION
        or retry_due(game, now)
    )


def parse_args():
    parser = argparse.ArgumentParser(
        description="Enrich catalog media through parallel worker groups while keeping one catalog writer."
    )
    parser.add_argument("--batch", type=int, default=720, help="Maximum games to enrich in one clustered round.")
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_TOTAL_WORKERS,
        help=f"Total parallel HTTP workers shared by all groups (max {MAX_TOTAL_WORKERS}).",
    )
    parser.add_argument("--groups", type=int, default=DEFAULT_GROUPS, help="Independent parallel connection-pool groups.")
    parser.add_argument("--refresh", action="store_true", help="Recheck entries already on current parser versions.")
    return parser.parse_args()


def partition_candidates(items, groups):
    if not items:
        return []
    count = max(1, min(int(groups), len(items)))
    shards = [[] for _ in range(count)]
    for index, item in enumerate(items):
        shards[index % count].append(item)
    return [shard for shard in shards if shard]


def worker_allocation(total_workers, group_count):
    total_workers = max(group_count, min(int(total_workers), MAX_TOTAL_WORKERS))
    base_workers, remainder = divmod(total_workers, group_count)
    return [base_workers + (1 if index < remainder else 0) for index in range(group_count)]


def run_group(group_index, games, workers):
    updates = {}
    failures = 0
    messages = []
    with httpx.Client(
        headers=base.HEADERS,
        timeout=httpx.Timeout(25.0, connect=15.0),
        limits=httpx.Limits(max_connections=workers + 2, max_keepalive_connections=workers),
        follow_redirects=True,
        http2=True,
    ) as client:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"media-g{group_index}") as executor:
            futures = {executor.submit(base.enrich_one, client, game): game["id"] for game in games}
            for future in as_completed(futures):
                game_id = futures[future]
                try:
                    _, media, details = future.result()
                    updates[game_id] = (media, details)
                    gif_count = sum(1 for item in media if item.get("type") == "gif")
                    messages.append(
                        f"group {group_index}: {game_id}: {len(media)} media ({gif_count} gif); "
                        f"description={'yes' if details.get('description') else 'no'}"
                    )
                except Exception as exc:
                    failures += 1
                    messages.append(f"group {group_index}: {game_id}: ERROR {type(exc).__name__}: {exc}")
    return updates, failures, messages


def main():
    args = parse_args()
    payload = base.load_catalog()
    games = payload["games"]

    now = datetime.now(timezone.utc)
    candidates = [game for game in games if is_candidate(game, now, args.refresh)]
    candidates.sort(key=lambda game: game.get("post_date") or "", reverse=True)
    candidates = candidates[: max(1, args.batch)]
    if not candidates:
        print("No details/media enrichment work needed.")
        return

    total_workers = max(1, min(args.workers, MAX_TOTAL_WORKERS))
    group_count = max(1, min(args.groups, total_workers, len(candidates)))
    shards = partition_candidates(candidates, group_count)
    allocations = worker_allocation(total_workers, len(shards))

    print(
        f"details/media candidates: {len(candidates)}; groups: {len(shards)}; "
        f"total workers: {sum(allocations)}; group workers: {allocations}; "
        f"media=v{MEDIA_VERSION}; details=v{DETAILS_VERSION}"
    )

    updates = {}
    failures = 0
    with ThreadPoolExecutor(max_workers=len(shards), thread_name_prefix="media-group") as group_executor:
        futures = {
            group_executor.submit(run_group, index + 1, shard, allocations[index]): index + 1
            for index, shard in enumerate(shards)
        }
        for future in as_completed(futures):
            group_updates, group_failures, messages = future.result()
            updates.update(group_updates)
            failures += group_failures
            for message in messages:
                print(message)

    if not updates:
        print(f"No successful detail/media updates; failures={failures}")
        return

    checked_at = datetime.now(timezone.utc).isoformat()
    changed = 0
    for game in games:
        if game.get("id") not in updates:
            continue
        new_media, new_details = updates[game["id"]]
        # A failed/empty extraction must never discard content already collected.
        old_media = game.get("media") if isinstance(game.get("media"), list) else []
        old_details = game.get("details") if isinstance(game.get("details"), dict) else {}
        new_media = new_media or old_media
        new_details = {
            key: (value if value else old_details.get(key, value))
            for key, value in new_details.items()
        }
        empty_now = not has_public_content({"media": new_media, "details": new_details})
        if (
            game.get("media") != new_media
            or game.get("media_version") != MEDIA_VERSION
            or game.get("details") != new_details
            or game.get("details_version") != DETAILS_VERSION
            or not game.get("media_checked_at")
            or not game.get("details_checked_at")
            or (empty_now and not game.get("enrichment_empty_checked_at"))
            or (not empty_now and game.get("enrichment_empty_checked_at"))
        ):
            game["media"] = new_media
            game["media_version"] = MEDIA_VERSION
            game["media_checked_at"] = checked_at
            game["details"] = new_details
            game["details_version"] = DETAILS_VERSION
            game["details_checked_at"] = checked_at
            if empty_now:
                game["enrichment_empty_checked_at"] = checked_at
            else:
                game.pop("enrichment_empty_checked_at", None)
            changed += 1

    if not changed:
        print("Details/media data unchanged.")
        return

    payload["generated_at"] = datetime.now(timezone.utc).isoformat()
    base.CATALOG.write_text(base.json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"Clustered details/media enrichment updated {changed} games; failures={failures}; "
        f"groups={len(shards)}; workers={sum(allocations)}."
    )


if __name__ == "__main__":
    main()
