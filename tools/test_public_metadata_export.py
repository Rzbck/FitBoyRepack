#!/usr/bin/env python3
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from export_public_metadata import export_snapshot
import publish_public_metadata as publisher

ROOT = Path(__file__).resolve().parents[1]


def make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE jobs (
          game_id TEXT PRIMARY KEY,
          status TEXT NOT NULL,
          active INTEGER NOT NULL
        );
        CREATE TABLE results (
          game_id TEXT PRIMARY KEY,
          canonical_title TEXT,
          release_date TEXT,
          genres_json TEXT NOT NULL,
          developer TEXT,
          publisher TEXT,
          platforms_json TEXT NOT NULL,
          confidence REAL NOT NULL,
          evidence_json TEXT NOT NULL,
          checked_at TEXT NOT NULL,
          raw_json TEXT
        );
        """
    )

    rows = [
        ("alpha", "done", 1, "Alpha Prime", "2024-01-02", '["Action","Adventure"]', "Studio A", "Publisher A", '["Windows","PlayStation 5"]', 0.97, '["https://www.wikidata.org/wiki/Q123"]'),
        ("beta", "review", 1, "Beta", "2022-03-04", '["Puzzle"]', "Studio B", "Publisher B", '["Windows"]', 0.99, '["https://www.wikidata.org/wiki/Q456"]'),
        ("gamma", "done", 1, "Gamma", "2021-05-06", '["RPG"]', "Studio C", "Publisher C", '["Windows"]', 0.85, '["https://www.wikidata.org/wiki/Q789"]'),
        ("delta", "done", 1, "Delta", "2020-07-08", '[]', "Studio D", "Publisher D", '["Windows"]', 0.99, '["https://www.wikidata.org/wiki/Q999"]'),
    ]
    for row in rows:
        game_id, status, active, canonical, release, genres, developer, publisher, platforms, confidence, evidence = row
        conn.execute("INSERT INTO jobs(game_id,status,active) VALUES(?,?,?)", (game_id, status, active))
        conn.execute(
            """
            INSERT INTO results(
              game_id,canonical_title,release_date,genres_json,developer,publisher,
              platforms_json,confidence,evidence_json,checked_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            (
                game_id,
                canonical,
                release,
                genres,
                developer,
                publisher,
                platforms,
                confidence,
                evidence,
                "2026-10-02T12:00:00+00:00",
            ),
        )
    conn.execute("UPDATE results SET raw_json=? WHERE game_id='alpha'",(json.dumps({"candidate":{"id":"Q123","label":"Alpha Prime","release_dates":["2024-01-02","2025-01-02","2024-02-30","2025-01-02"]},"private":"not exported"}),))
    conn.commit()
    conn.close()


def make_source(path: Path) -> None:
    payload = {
        "catalog_version": 1,
        "generated_at": "2026-10-02T12:00:00+00:00",
        "games": [
            {
                "id": "alpha",
                "title": "Alpha Repack",
                "source_url": "https://example.invalid/alpha",
                "post_date": "2026-09-30",
                "genres": ["Shooter"],
                "repack_size": "10 GB",
                "details_version": 1,
                "media_version": 7,
                "details": {},
                "media": [],
            },
            {
                "id": "beta",
                "title": "Beta",
                "source_url": "https://example.invalid/beta",
                "post_date": "2026-09-29",
                "genres": ["Puzzle"],
                "details_version": 1,
                "media_version": 7,
                "details": {},
                "media": [],
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def main() -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        db = temp / "catalog.sqlite3"
        snapshot = temp / "site" / "data" / "metadata-enrichment.json"
        source = temp / "site" / "data" / "games.json"
        site_root = temp / "site"

        make_db(db)
        make_source(source)

        stats = export_snapshot(db, snapshot, 0.90)
        assert stats["exported"] == 1
        assert stats["skipped_incomplete"] == 1

        public = json.loads(snapshot.read_text(encoding="utf-8"))
        assert public["count"] == 1
        assert set(public["games"]) == {"alpha"}
        assert public["games"]["alpha"]["release_dates"]==["2024-01-02","2025-01-02"]
        assert "raw_json" not in public["games"]["alpha"]
        alpha = public["games"]["alpha"]
        assert alpha["canonical_title"] == "Alpha Prime"
        assert alpha["wikidata_id"] == "Q123"
        assert "raw_json" not in alpha and "notes" not in alpha and "description_fr" not in alpha

        source.with_name("steam-ratings.json").write_text(json.dumps({
            "rating_version":1,"generated_at":"2026-11-24T00:00:00Z",
            "games":{"beta":{"status":"rated","steam_appid":123,"steam_store_name":"Beta",
                              "store_verified_at":"2026-11-24T00:00:00Z"}}
        }),encoding="utf-8")

        source.with_name("steam-release-seed.json").write_text(json.dumps({
            "seed_version":1,"generated_at":"2026-11-24T00:00:00Z",
            "games":{"beta":{"steam_appid":123,"steam_release_appid":123,"steam_store_name":"Beta",
                              "steam_release_checked_at":"2020-06-01T00:00:00Z","steam_release_date":"2020-05-06"}}
        }),encoding="utf-8")
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "build_site_data.py"),
                "--source",
                str(source),
                "--site-root",
                str(site_root),
                "--metadata",
                str(snapshot),
            ],
            cwd=ROOT,
            check=True,
        )

        catalog = json.loads((site_root / "data" / "catalog.json").read_text(encoding="utf-8"))
        health = json.loads((site_root / "data" / "health.json").read_text(encoding="utf-8"))
        search = json.loads((site_root / "data" / "search-index.json").read_text(encoding="utf-8"))

        first = catalog["games"][0]
        assert first["id"] == "alpha"
        assert first["metadata_ready"] is True
        assert first["game_release_date"] == "2024-01-02"
        assert catalog["games"][1]["metadata_ready"] is False
        beta=catalog["games"][1]
        assert beta["game_release_date"]=="2020-05-06" and beta["game_release_source"]=="steam"
        assert beta["year"]==2020 and beta["game_release_precision"]=="day"
        beta_detail=json.loads((site_root/beta["detail_path"]).read_text(encoding="utf-8"))
        assert beta_detail["game_release_date"]==beta["game_release_date"]
        assert beta_detail["verified_steam_appid"]==123
        assert 1 in search["prefixes"]["2020"]
        assert health["release_dates_steam"]==1
        assert search["steam_generated_at"]==catalog["steam_generated_at"]
        assert search["steam_release_seed_generated_at"]==catalog["steam_release_seed_generated_at"]=="2026-11-24T00:00:00Z"

        detail_path = site_root / first["detail_path"]
        detail = json.loads(detail_path.read_text(encoding="utf-8"))
        assert detail["verified_metadata"]["developer"] == "Studio A"
        assert detail["title"] == "Alpha Repack"
        assert "verified_steam_appid" not in detail

        assert health["metadata_verified"] == 1
        assert health["coverage"]["metadata"] == 50.0
        assert health["metadata_unmatched"] == 0
        assert 0 in search["prefixes"]["prime"]
        assert 0 in search["prefixes"]["2024"]
        assert 0 in search["prefixes"]["action"]

        ratings_path=source.with_name("steam-ratings.json")
        ratings=json.loads(ratings_path.read_text(encoding="utf-8"))
        ratings["games"]["alpha"]={"status":"rated","steam_appid":789,"store_name":"Alpha Prime",
            "store_verified_at":"2026-11-24T00:00:00Z","steam_release_appid":789,
            "steam_release_date":"2025-01-02"}
        ratings["games"]["beta"]["steam_metadata"]={"appid":123,"store_name":"Beta",
            "catalog_title":catalog["games"][1]["title"],"checked_at":"2026-11-24T00:00:00Z",
            "fields":{"genres":["Action"],"developer":"Steam Studio","publisher":"Steam Publisher","platforms":["Windows"]}}
        ratings_path.write_text(json.dumps(ratings),encoding="utf-8")
        subprocess.run([sys.executable,str(ROOT/"tools"/"build_site_data.py"),
            "--source",str(source),"--site-root",str(site_root),"--metadata",str(snapshot)],cwd=ROOT,check=True)
        enriched=json.loads((site_root/"data"/"catalog.json").read_text(encoding="utf-8"))
        enriched_health=json.loads((site_root/"data"/"health.json").read_text(encoding="utf-8"))
        assert enriched["games"][1]["metadata_developer"]=="Steam Studio"
        assert enriched["games"][1]["metadata_field_sources"]["developer"]=="steam"
        assert enriched_health["metadata_verified"]==1
        assert enriched_health["metadata_steam_only"]==1
        assert enriched_health["metadata_effective"]==2
        assert enriched_health["release_date_steam_also_wikidata"]==1
        assert enriched["games"][0]["game_release_date"]=="2024-01-02"
        assert enriched["games"][0]["steam_release_date"]=="2025-01-02"
        assert enriched["games"][0]["game_release_conflict"] is True
        assert json.loads(detail_path.read_text(encoding="utf-8"))["release_date_difference"]["steam_also_wikidata"] is True
        enriched_detail=json.loads((site_root/beta["detail_path"]).read_text(encoding="utf-8"))
        assert enriched_detail["verified_metadata"]["field_sources"]["platforms"]=="steam"

        # An explicitly reviewed edition supersedes only its known wrong QID.
        evidence=source.with_name("edition-evidence.json")
        evidence.write_text(json.dumps({"version":1,"games":{"alpha":{
            "catalog_title":"Alpha Repack","appid":456,"store_name":"Alpha Enhanced",
            "excluded_qid":"Q123"}}}),encoding="utf-8")
        ratings_path=source.with_name("steam-ratings.json")
        ratings=json.loads(ratings_path.read_text(encoding="utf-8"))
        ratings["games"]["alpha"]={"status":"rated","steam_appid":456,
            "steam_store_name":"Alpha Enhanced","store_verified_at":"2026-11-24T00:00:00Z",
            "steam_release_appid":456,"steam_release_date":"2025-01-02"}
        ratings_path.write_text(json.dumps(ratings),encoding="utf-8")
        subprocess.run([sys.executable,str(ROOT/"tools"/"build_site_data.py"),
            "--source",str(source),"--site-root",str(site_root),"--metadata",str(snapshot)],
            cwd=ROOT,check=True)
        corrected=json.loads(detail_path.read_text(encoding="utf-8"))
        corrected_health=json.loads((site_root/"data"/"health.json").read_text(encoding="utf-8"))
        assert "verified_metadata" not in corrected
        assert corrected["verified_steam_appid"]==456
        assert corrected["game_release_date"]=="2025-01-02"
        assert corrected_health["metadata_excluded_edition"]==1
        assert corrected_health["metadata_unmatched"]==0

        # A fresh export changes generated_at every run. The publisher must not
        # create a Git commit / Pages deployment when metadata itself is identical.
        remote_payload = dict(public)
        remote_payload["generated_at"] = "2026-10-02T12:00:00+00:00"
        remote_bytes = (json.dumps(remote_payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")

        original_remote = publisher._remote_content
        original_request = publisher._request_json
        writes = []
        try:
            publisher._remote_content = lambda *_args, **_kwargs: ("remote-sha", remote_bytes)
            publisher._request_json = lambda *_args, **_kwargs: writes.append((_args, _kwargs)) or {}
            publish_stats = publisher.publish_snapshot(
                snapshot,
                repository="Rzbck/FitBoyRepack",
                path="site/data/metadata-enrichment.json",
                branch="main",
                token="test-token",
            )
        finally:
            publisher._remote_content = original_remote
            publisher._request_json = original_request

        assert publish_stats["changed"] is False
        assert writes == []

        # GitHub's Contents API returns no inline content for snapshots above
        # 1 MiB. The publisher must fall back to the raw media response.
        original_json = publisher._request_json
        original_bytes = publisher._request_bytes
        try:
            publisher._request_json = lambda *_args, **_kwargs: {
                "sha": "large-file-sha",
                "content": "",
                "encoding": "none",
            }
            publisher._request_bytes = lambda *_args, **_kwargs: remote_bytes
            remote_sha, large_remote = publisher._remote_content(
                "Rzbck/FitBoyRepack",
                "site/data/metadata-enrichment.json",
                "main",
                "test-token",
            )
        finally:
            publisher._request_json = original_json
            publisher._request_bytes = original_bytes

        assert remote_sha == "large-file-sha"
        assert large_remote == remote_bytes

    print("public metadata export + front merge + idempotent large-snapshot publish OK")


if __name__ == "__main__":
    main()
