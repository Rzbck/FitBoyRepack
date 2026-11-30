#!/usr/bin/env python3
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import update_steam_ratings as bot
import steam_schedule_guard as cadence
from datetime import datetime, timedelta, timezone


def entity(appid):
    return {"claims": {"P1733": [{"rank": "normal", "mainsnak": {"datavalue": {"value": str(appid)}}}]}}


class SteamRatingBotTests(unittest.TestCase):
    def test_reviewed_edition_import_and_idempotence(self):
        from reviewed_editions import import_observations, confirmed, exclude_metadata
        now=bot.utc_now()
        stamp=bot.iso(now)
        game={"id":"edition","title":"Game Enhanced Edition"}
        old={"steam_appid":10,"steam_store_name":"Game","store_verified_at":stamp,
             "status":"rated","positive":99,"total_reviews":100,"wikidata_id":"Q10"}
        evidence={"edition":{"catalog_title":game["title"],"previous_appid":10,
                    "previous_name":"Game","excluded_qid":"Q10","appid":20,
                    "store_name":"Game Enhanced Edition","release_date":"2020-01-01",
                    "observed_at":stamp,"reviews":{"status":"rated","positive":8,
                        "negative":2,"total_reviews":10,"positive_percent":80.0,"review_checked_at":stamp}}}
        rows={"edition":dict(old)}
        self.assertEqual(import_observations([game],rows,evidence,now),1)
        self.assertEqual(rows["edition"]["steam_appid"],20)
        self.assertEqual(rows["edition"]["total_reviews"],10)
        self.assertEqual(rows["edition"]["steam_release_appid"],20)
        self.assertNotIn("wikidata_id",rows["edition"])
        self.assertTrue(confirmed(game,rows["edition"],evidence))
        self.assertTrue(exclude_metadata(game,{"wikidata_id":"Q10"},evidence))
        self.assertFalse(exclude_metadata(game,{"wikidata_id":"Q20"},evidence))
        self.assertEqual(import_observations([game],rows,evidence,now),0)
        for changed_game,changed_row in [({**game,"title":"Game II"},old),(game,{**old,"steam_appid":99}),
                                          (game,{**old,"steam_store_name":"Another Game"})]:
            rows={"edition":dict(changed_row)}
            self.assertEqual(import_observations([changed_game],rows,evidence,now),0)
            self.assertEqual(rows["edition"],changed_row)

    def test_directors_cut_apostrophe_equivalence(self):
        from steam_metadata import markers, eligible
        row={"status":"rated","steam_appid":10,"steam_store_name":"Game Director's Cut",
            "store_verified_at":bot.iso(bot.utc_now())}
        self.assertEqual(markers("Game Director\u2019s Cut"),markers(row["steam_store_name"]))
        self.assertTrue(eligible({"title":"Game Director\u2019s Cut"},row))
        self.assertFalse(eligible({"title":"Game"},row))
        self.assertFalse(eligible({"title":"Game Enhanced Edition"},row))

    def test_reviewed_qid_only_exclusion_does_not_change_ratings(self):
        from reviewed_editions import import_observations,confirmed,exclude_metadata
        game={"id":"g","title":"Game"}
        row={"status":"rated","steam_appid":10,"steam_store_name":"Game",
            "store_verified_at":bot.iso(bot.utc_now()),"total_reviews":100}
        evidence={"g":{"catalog_title":"Game","appid":10,"store_name":"Game","excluded_qid":"Q123"}}
        rows={"g":dict(row)}
        self.assertEqual(import_observations([game],rows,evidence,bot.utc_now()),0)
        self.assertEqual(rows["g"],row)
        self.assertTrue(confirmed(game,row,evidence))
        self.assertFalse(confirmed(game,{**row,"steam_appid":20},evidence))
        self.assertFalse(confirmed({**game,"title":"Game II"},row,evidence))
        self.assertTrue(exclude_metadata(game,{"wikidata_id":"Q123"},evidence))
        self.assertFalse(exclude_metadata(game,{"wikidata_id":"Q456"},evidence))

    def test_steam_metadata_merge_and_identity(self):
        from steam_metadata import parse_store_fields,observation,merge,current_observation
        game={"id":"g","title":"Game"}
        row={"status":"rated","steam_appid":10,"steam_store_name":"Game","store_verified_at":bot.iso(bot.utc_now())}
        fields=parse_store_fields({"developers":["Studio","Studio","<bad>"],"publishers":["Publisher"],
            "genres":[{"description":"Action"},{"description":"Action"}],
            "platforms":{"windows":True,"mac":False,"linux":True}})
        self.assertEqual(fields,{"developer":"Studio","publisher":"Publisher","genres":["Action"],"platforms":["Windows","Linux"]})
        self.assertTrue(observation(game,row,{"name":"Game","type":"game","metadata_fields":fields},bot.iso(bot.utc_now())))
        wiki={"developer":"Original Studio","genres":["adventure"],"release_date":"2019-01-01","evidence_urls":["https://www.wikidata.org/wiki/Q1"]}
        merged,sources=merge(game,wiki,row)
        self.assertEqual(merged["developer"],"Original Studio")
        self.assertEqual(merged["genres"],["adventure"])
        self.assertEqual(sources,{"publisher":"steam","platforms":"steam"})
        self.assertEqual(merged["field_sources"]["developer"],"wikidata")
        self.assertEqual(merged["release_date"],"2019-01-01")
        self.assertEqual(merge(game,None,row)[0]["developer"],"Studio")
        self.assertIsNone(current_observation(game,{**row,"steam_appid":11}))
        self.assertIsNone(current_observation({**game,"title":"Game II"},row))
        self.assertFalse(observation({"id":"g","title":"Game Definitive Edition"},row,
                        {"name":"Game","type":"game","metadata_fields":fields},bot.iso(bot.utc_now())))
        self.assertFalse(observation(game,row,{"name":"Other","type":"game","metadata_fields":fields},bot.iso(bot.utc_now())))

    def test_metadata_backfill_preserves_ratings_and_dates(self):
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root)
            source,meta,cache=[folder/n for n in ("games.json","meta.json","cache.json")]
            source.write_text(json.dumps({"games":[{"id":"a","title":"First"},{"id":"b","title":"Second"}]}),encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":{"a":{"developer":"Wiki Studio"}}}),encoding="utf-8")
            stamp=bot.iso(bot.utc_now())
            def row(app,name):
                return {"status":"rated","steam_appid":app,"steam_store_name":name,"store_verified_at":stamp,
                    "review_checked_at":stamp,"steam_release_checked_at":stamp,"steam_release_appid":app,
                    "steam_release_date":"2020-01-01","positive":90,"negative":10,"total_reviews":100,"positive_percent":90.0}
            old={"a":row(111,"First"),"b":row(222,"Second")}
            cache.write_text(json.dumps({"rating_version":1,"games":old}),encoding="utf-8")
            args=Namespace(resolve_limit=0,reviews_limit=0,fallback_limit=0,store_fallback_limit=0,store_details_limit=1,pause=0,dry_run=False)
            with patch.object(bot,"CATALOG",source),patch.object(bot,"METADATA",meta),patch.object(bot,"OUTPUT",cache),patch.object(bot,"store_details",side_effect=lambda app:{"type":"game","name":{111:"First",222:"Second"}[app],"metadata_fields":{"developer":"Steam Studio"}}) as store:
                self.assertEqual(bot.update(args)["store_metadata_backfill_attempts"],1)
                self.assertEqual(store.call_args.args[0],222)
                self.assertEqual(bot.update(args)["store_metadata_backfill_attempts"],1)
                self.assertEqual(bot.update(args)["store_checks_this_run"],0)
            rows=json.loads(cache.read_text(encoding="utf-8"))["games"]
            for k in old:
                self.assertEqual({x:rows[k][x] for x in old[k]},old[k])
                self.assertEqual(rows[k]["steam_metadata"]["appid"],old[k]["steam_appid"])

    def test_new_wikidata_appid_cannot_replace_verified_store(self):
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root)
            source,meta,cache=[folder/n for n in ("games.json","meta.json","cache.json")]
            source.write_text(json.dumps({"games":[{"id":"g","title":"Game"}]}),encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":{"g":{"evidence_urls":["https://www.wikidata.org/wiki/Q22"]}}}),encoding="utf-8")
            stamp=bot.iso(bot.utc_now())
            old={"status":"rated","steam_appid":111,"steam_store_name":"Game","store_verified_at":stamp,
                 "wikidata_id":"Q11","review_checked_at":stamp,"steam_release_checked_at":stamp,"steam_release_date":"2020-01-01",
                 "steam_release_appid":111,"total_reviews":100,"positive":90,"negative":10,"positive_percent":90}
            cache.write_text(json.dumps({"rating_version":1,"games":{"g":old}}),encoding="utf-8")
            args=Namespace(resolve_limit=10,reviews_limit=0,fallback_limit=0,store_fallback_limit=0,store_details_limit=0,pause=0,dry_run=False)
            with patch.object(bot,"CATALOG",source),patch.object(bot,"METADATA",meta),patch.object(bot,"OUTPUT",cache),patch.object(bot,"wikidata_entities",return_value={"Q22":entity(222)}) as lookup:
                bot.update(args);bot.update(args)
                lookup.assert_called_once()
            row=json.loads(cache.read_text(encoding="utf-8"))["games"]["g"]
            self.assertEqual({k:row[k] for k in old},old)
            self.assertEqual(row["wikidata_appid_observation"]["candidate_appid"],222)

    def test_fair_backfill_with_full_date_queue(self):
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root)
            source,meta,cache=[folder/n for n in ("games.json","meta.json","cache.json")]
            stamp=bot.iso(bot.utc_now())
            games=[];rows={};wiki={}
            for i in range(40):
                k=f"g{i}";name=f"Game {i}";appid=1000+i
                games.append({"id":k,"title":name})
                rows[k]={"status":"rated","steam_appid":appid,"steam_store_name":name,"store_verified_at":stamp,
                    "review_checked_at":stamp,"positive":90,"negative":10,"total_reviews":100,"positive_percent":90}
                if i<30:wiki[k]={"release_date":"2020-01-01"}
                else:rows[k].update({"steam_release_date":"2020-01-01","steam_release_appid":appid,"steam_release_checked_at":stamp})
            source.write_text(json.dumps({"games":games}),encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":wiki}),encoding="utf-8")
            cache.write_text(json.dumps({"rating_version":1,"games":rows}),encoding="utf-8")
            args=Namespace(resolve_limit=0,reviews_limit=0,fallback_limit=0,store_fallback_limit=0,store_details_limit=25,pause=0,dry_run=False)
            def details(app):
                return {"type":"game","name":f"Game {app-1000}","release_date":"2020-01-01",
                        "metadata_fields":{"developer":"Studio","genres":["Action"]}}
            with patch.object(bot,"CATALOG",source),patch.object(bot,"METADATA",meta),patch.object(bot,"OUTPUT",cache),patch.object(bot,"store_details",side_effect=details) as store:
                stats=bot.update(args)
                self.assertEqual(stats["store_date_backfill_attempts"],15)
                self.assertEqual(stats["store_metadata_backfill_attempts"],10)
                self.assertEqual(stats["store_checks_this_run"],25)
                self.assertEqual(store.call_count,25)
            out=json.loads(cache.read_text(encoding="utf-8"))["games"]
            for i in range(30,40):
                self.assertEqual(out[f"g{i}"]["steam_metadata"]["fields"]["developer"],"Studio")
            for k in rows:self.assertEqual(out[k]["positive_percent"],90)

    def test_store_unavailable_cooldown_shared_and_preserves_scores(self):
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root)
            source,meta,cache=[folder/n for n in ("games.json","meta.json","cache.json")]
            now=bot.utc_now()
            stamp=bot.iso(now-timedelta(days=30))
            source.write_text(json.dumps({"games":[{"id":"a","title":"Game"},{"id":"b","title":"Game Deluxe"}]}),encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":{}}),encoding="utf-8")
            old={"status":"rated","steam_appid":111,"review_checked_at":stamp,"total_reviews":100,"positive_percent":90}
            cache.write_text(json.dumps({"rating_version":1,"games":{"a":old,"b":old}}),encoding="utf-8")
            args=Namespace(resolve_limit=0,reviews_limit=10,fallback_limit=0,store_fallback_limit=0,store_details_limit=25,pause=0,dry_run=False)
            with patch.object(bot,"CATALOG",source),patch.object(bot,"METADATA",meta),patch.object(bot,"OUTPUT",cache),patch.object(bot,"utc_now",return_value=now) as clock,patch.object(bot,"store_details",side_effect=bot.StoreUnavailable("not public")) as store:
                self.assertEqual(bot.update(args)["store_unavailable_deferred"],2)
                store.assert_called_once_with(111)
                self.assertEqual(bot.update(args)["store_checks_this_run"],0)
                clock.return_value=now+timedelta(days=7)
                self.assertEqual(bot.update(args)["store_checks_this_run"],1)
                self.assertEqual(store.call_count,2)
            out=json.loads(cache.read_text(encoding="utf-8"))["games"]
            for row in out.values():
                self.assertEqual({k:row[k] for k in old},old)
                self.assertEqual(row["store_unavailable"]["appid"],111)
            from steam_lookup_state import store_retry_due
            self.assertTrue(store_retry_due({**out["a"],"steam_appid":222},now))

    def test_store_explicit_unavailable_is_distinct_from_malformed(self):
        with patch.object(bot,"get_json",return_value={"111":{"success":False}}):
            with self.assertRaises(bot.StoreUnavailable):bot.store_details(111,pause=0)
        with patch.object(bot,"get_json",return_value={}):
            with self.assertRaises(ValueError) as caught:bot.store_details(111,pause=0)
            self.assertNotIsInstance(caught.exception,bot.StoreUnavailable)

    def test_wikidata_missing_multiple_and_conflict(self):
        from steam_lookup_state import wikidata_observation_kind
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root);source,meta,cache=[folder/n for n in ("games.json","meta.json","cache.json")]
            stamp=bot.iso(bot.utc_now())
            games=[{"id":k,"title":k} for k in ("missing","multiple","conflict","agree")]
            wiki={g["id"]:{"evidence_urls":[f"https://www.wikidata.org/wiki/Q{i+1}"]} for i,g in enumerate(games)}
            rows={g["id"]:{"status":"rated","steam_appid":111,"steam_store_name":g["title"],"store_verified_at":stamp,"review_checked_at":stamp,"total_reviews":10} for g in games}
            source.write_text(json.dumps({"games":games}),encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":wiki}),encoding="utf-8")
            cache.write_text(json.dumps({"rating_version":1,"games":rows}),encoding="utf-8")
            multi={"claims":{"P1733":entity(111)["claims"]["P1733"]+entity(222)["claims"]["P1733"]}}
            args=Namespace(resolve_limit=10,reviews_limit=0,fallback_limit=0,store_fallback_limit=0,store_details_limit=0,pause=0,dry_run=False)
            with patch.object(bot,"CATALOG",source),patch.object(bot,"METADATA",meta),patch.object(bot,"OUTPUT",cache),patch.object(bot,"wikidata_entities",return_value={"Q2":multi,"Q3":entity(222),"Q4":entity(111)}) as lookup:
                stats=bot.update(args);bot.update(args)
                lookup.assert_called_once()
            out=json.loads(cache.read_text(encoding="utf-8"))["games"]
            self.assertEqual(stats["wikidata_appid_disagreements"],1)
            self.assertEqual(stats["wikidata_appid_missing"],1)
            self.assertEqual(stats["wikidata_appid_multiple"],1)
            self.assertEqual(stats["wikidata_appid_unclassified"],0)
            for k in ("missing","multiple","conflict"):
                self.assertEqual(wikidata_observation_kind(out[k]),k)
                self.assertEqual(out[k]["steam_appid"],111)
            self.assertEqual(out["multiple"]["wikidata_appid_observation"]["candidate_appids"],[111,222])
            self.assertIsNone(wikidata_observation_kind(out["agree"]))

    def test_common_catalog_annotations(self):
        for original, expected in [
            ("11F + Windows 7 Fix","11F"),
            ("35MM v1.1","35MM"),
            ("9 Monkeys of Shaolin + Update 2","9 Monkeys of Shaolin"),
            ("AI.VI + Bonus OST","AI.VI"),
            ("Dialtown: Phone Dating Sim + Roger’s Route DLC + Bonus OST","Dialtown: Phone Dating Sim + Roger’s Route DLC + Bonus OST"),
            ("Tony Hawk's Pro Skater 1 + 2","Tony Hawk's Pro Skater 1 + 2"),
            ("Divinity: Original Sin Enhanced Edition","Divinity: Original Sin Enhanced Edition"),
            ("Game II","Game II"),
            ("Game V8","Game V8"),
        ]:
            self.assertEqual(bot.clean_title(original),expected)
        self.assertTrue(bot.store_verified({"title":"11F + Windows 7 Fix"},{},{"name":"11F","type":"game"}))

    def test_store_details_release_date(self):
        with patch.object(bot,"get_json",return_value={"281990":{"success":True,"data":{"name":"Stellaris","type":"game","release_date":{"coming_soon":False,"date":"May 9, 2016"}}}}) as request:
            details=bot.store_details(281990,pause=0)
            self.assertEqual(details["release_date"],"2016-05-09")
            self.assertEqual(request.call_args.args[1]["filters"],"basic,release_date,genres,developers,publishers,platforms")

    def test_date_migration_preserves_reviews_and_request_budget(self):
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root)
            source,meta,cache=[folder/n for n in ("games.json","meta.json","cache.json")]
            source.write_text(json.dumps({"games":[{"id":"flick","title":"Flick","post_date":"2026-11-24T00:00:00Z"}]}),encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":{}}),encoding="utf-8")
            now=bot.iso(bot.utc_now())
            old={"status":"rated","steam_appid":4450660,"store_verified_at":now,"review_checked_at":now,"positive":70,"negative":2,"total_reviews":72,"positive_percent":97.2}
            cache.write_text(json.dumps({"rating_version":1,"games":{"flick":old}}),encoding="utf-8")
            args=Namespace(resolve_limit=0,reviews_limit=0,fallback_limit=0,store_fallback_limit=0,store_details_limit=1,pause=0,dry_run=False)
            with patch.object(bot,"CATALOG",source),patch.object(bot,"METADATA",meta),patch.object(bot,"OUTPUT",cache),patch.object(bot,"store_details",return_value={"name":"Flick","type":"game","release_date":"2026-11-19","metadata_fields":{"genres":["Action"],"developer":"Studio"}}) as store:
                stats=bot.update(args)
                self.assertEqual(stats["store_checks_this_run"],1)
                self.assertEqual(bot.update(args)["store_checks_this_run"],0)
                self.assertEqual(store.call_count,1)
            row=json.loads(cache.read_text(encoding="utf-8"))["games"]["flick"]
            self.assertEqual(row["steam_release_date"],"2026-11-19")
            self.assertEqual(row["steam_release_appid"],4450660)
            for key in ("positive","negative","positive_percent","total_reviews","review_checked_at"):
                self.assertEqual(row[key],old[key])
            bot.invalidate_match(row,"wrong_game")
            self.assertNotIn("steam_release_date",row)

    def test_wikidata_claims(self):
        self.assertEqual(bot.steam_id_from_entity(entity(12345)), 12345)
        self.assertIsNone(bot.steam_id_from_entity({"claims": {}}))
        self.assertIsNone(bot.steam_id_from_entity({"claims": {"P1733": [
            {"mainsnak": {"datavalue": {"value": "111"}}},
            {"mainsnak": {"datavalue": {"value": "222"}}},
        ]}}))

    def test_normalization_and_qids(self):
        self.assertEqual(bot.normalize("Pokémon: RÉTRO"), "pokemon retro")
        self.assertEqual(bot.qid_from_metadata({"evidence_urls": ["https://www.wikidata.org/wiki/Q123"]}), "Q123")
        self.assertIsNone(bot.qid_from_metadata({"evidence_urls": ["https://example.com/wiki/Q123"]}))
        self.assertEqual(bot.clean_title("Sample Game - v1.2 + 3 DLCs"), "Sample Game")

    def test_incremental_cache_and_new_games(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            games = [{"id": "a", "title": "First", "post_date": "2026-11-21T00:00:00Z"}]
            metadata = {"metadata_version": 1, "games": {
                "a": {"evidence_urls": ["https://www.wikidata.org/wiki/Q111"]},
                "b": {"evidence_urls": ["https://www.wikidata.org/wiki/Q222"]},
            }}
            source = directory / "games.json"
            meta = directory / "meta.json"
            output = directory / "ratings.json"
            def write():
                source.write_text(json.dumps({"games": games}), encoding="utf-8")
                meta.write_text(json.dumps(metadata), encoding="utf-8")
            write()
            args = Namespace(resolve_limit=10, reviews_limit=10, fallback_limit=0, pause=0, dry_run=False)
            calls = []
            def fetch_reviews(appid, pause):
                calls.append(appid)
                return {"status": "rated", "positive": 90, "negative": 10,
                        "total_reviews": 100, "positive_percent": 90,
                        "review_checked_at": bot.iso(bot.utc_now())}
            with patch.object(bot, "CATALOG", source), patch.object(bot, "METADATA", meta), \
                 patch.object(bot, "OUTPUT", output), patch.object(bot, "wikidata_entities",
                             side_effect=lambda q: {qid: entity(int(qid[1:])) for qid in q}), \
                 patch.object(bot, "collect_steam_reviews", side_effect=fetch_reviews), \
                 patch.object(bot, "store_details", side_effect=lambda appid: {
                     "name": {111: "First", 222: "Second"}[appid], "type": "game", "metadata_fields":{}}):
                self.assertEqual(bot.update(args)["rated"], 1)
                initial = output.read_text(encoding="utf-8")
                self.assertEqual(bot.update(args)["steam_calls_this_run"], 0)
                self.assertEqual(output.read_text(encoding="utf-8"), initial)
                games.insert(0, {"id": "b", "title": "Second", "post_date": "2026-11-22T00:00:00Z"})
                write()
                self.assertEqual(bot.update(args)["rated"], 2)
                self.assertEqual(calls, [111, 222])
                self.assertEqual(set(json.loads(output.read_text(encoding="utf-8"))["games"]), {"a", "b"})

    def test_rate_limit_preserves_cache(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "games.json"
            meta = directory / "metadata.json"
            output = directory / "cache.json"
            source.write_text(json.dumps({"games": [{"id": "c", "title": "Another"}]}), encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version": 1, "games": {
                "c": {"evidence_urls": ["https://www.wikidata.org/wiki/Q333"]}
            }}), encoding="utf-8")
            with patch.object(bot, "CATALOG", source), patch.object(bot, "METADATA", meta), \
                 patch.object(bot, "OUTPUT", output), patch.object(bot, "wikidata_entities",
                              return_value={"Q333": entity(333)}), \
                 patch.object(bot, "collect_steam_reviews", side_effect=bot.Cooldown("HTTP 429")), \
                 patch.object(bot, "store_details", return_value={"name": "Another", "type": "game"}):
                result = bot.update(Namespace(resolve_limit=10, reviews_limit=10,
                                               fallback_limit=0, pause=0, dry_run=False))
                self.assertEqual(result["pending"], 1)
                cache = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(cache["games"]["c"]["steam_appid"], 333)
                self.assertNotIn("positive_percent", cache["games"]["c"])

    def test_bounded_sparql_primary(self):
        qid="Q140630760"
        bindings=[{"item":{"value":"http://www.wikidata.org/entity/"+qid},"steam":{"value":"2502780"}}]
        with patch.object(bot,"get_json",return_value={"results":{"bindings":bindings}}) as request:
            data=bot.wikidata_entities([qid])
        self.assertEqual(bot.steam_id_from_entity(data[qid]),2502780)
        self.assertEqual(request.call_count,1)

    def test_action_api_fallback_when_sparql_unavailable(self):
        qid="Q140630760"
        with patch.object(bot,"get_json",side_effect=[{"error":"unexpected"},
                                                     {"entities":{qid:entity(2502780)}}]) as request:
            data=bot.wikidata_entities([qid])
        self.assertEqual(bot.steam_id_from_entity(data[qid]),2502780)
        self.assertEqual(request.call_count,2)

    def test_bad_steam_app_does_not_block_following_game(self):
        from urllib.error import HTTPError
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "games.json"
            metadata = directory / "metadata.json"
            output = directory / "ratings.json"
            source.write_text(json.dumps({"games": [
                {"id": "a", "title": "Bad app", "post_date": "2026-11-22T00:00:00Z"},
                {"id": "b", "title": "Good app", "post_date": "2026-11-21T00:00:00Z"},
            ]}), encoding="utf-8")
            metadata.write_text(json.dumps({"metadata_version": 1, "games": {
                "a": {"evidence_urls": ["https://www.wikidata.org/wiki/Q111"]},
                "b": {"evidence_urls": ["https://www.wikidata.org/wiki/Q222"]},
            }}), encoding="utf-8")
            def fake_review(appid, pause):
                if appid == 111:
                    raise HTTPError("https://api.steampowered.com", 404, "Missing", {}, None)
                return {"status": "rated", "positive": 90, "negative": 10,
                        "total_reviews": 100, "positive_percent": 90,
                        "review_checked_at": bot.iso(bot.utc_now())}
            with patch.object(bot, "CATALOG", source), patch.object(bot, "METADATA", metadata), \
                 patch.object(bot, "OUTPUT", output), patch.object(bot, "wikidata_entities",
                             side_effect=lambda q: {qid: entity(int(qid[1:])) for qid in q}), \
                 patch.object(bot, "collect_steam_reviews", side_effect=fake_review), \
                 patch.object(bot, "store_details", side_effect=lambda appid: {
                     "name": {111: "Bad app", 222: "Good app"}[appid], "type": "game"}):
                summary = bot.update(Namespace(resolve_limit=10, reviews_limit=10,
                                               fallback_limit=0, pause=0, dry_run=False))
            records = json.loads(output.read_text(encoding="utf-8"))["games"]
            self.assertEqual(records["a"]["status"], "unavailable")
            self.assertEqual(records["b"]["status"], "rated")
            self.assertEqual(summary["rated"], 1)


    def test_explicit_packaging_keeps_game_identity(self):
        for title, name in [
            ("Age of Wonders 4: 2026 Collector\u2019s Bundle - v1.0 + 18 DLCs", "Age of Wonders 4"),
            ("RoadCraft: 1-Year Anniversary Edition, v8.0 + 9 DLCs", "RoadCraft"),
            ("SnowRunner: 4-Year Anniversary Edition, v44.0 + 50 DLCs", "SnowRunner"),
            ("Oxygen Not Included: Complete Bundle, v1.0 + 7 DLCs", "Oxygen Not Included"),
            ("The Relic: First Guardian + DLC", "The Relic: First Guardian"),
            ("Demonschool: Deluxe Edition + 2 Bonus DLCs", "Demonschool"),
        ]:
            with self.subTest(title=title):
                self.assertTrue(bot.store_verified({"title": title}, {}, {"name": name, "type": "game"}))
                self.assertFalse(bot.store_verified({"title": title}, {}, {"name": name, "type": "dlc"}))
                self.assertFalse(bot.store_verified({"title": title}, {}, {"name": name + " II", "type": "game"}))
        self.assertFalse(bot.store_verified({"title": "RoadCraft 2: 1-Year Anniversary Edition"}, {}, {"name": "RoadCraft", "type": "game"}))

    def test_rule_upgrade_retries_recent_mismatch_once(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            source, meta, cache = [folder / name for name in ("games.json", "meta.json", "cache.json")]
            source.write_text(json.dumps({"games": [{"id":"roadcraft","title":"RoadCraft: 1-Year Anniversary Edition"}]}), encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":{}}), encoding="utf-8")
            cache.write_text(json.dumps({"rating_version":1,"games":{"roadcraft":{
                "status":"mismatch","invalid_steam_appid":2104890,
                "store_lookup_checked_at":bot.iso(bot.utc_now())
            }}}), encoding="utf-8")
            args = Namespace(resolve_limit=0, reviews_limit=0, fallback_limit=0,
                             store_fallback_limit=1, pause=0, dry_run=False)
            with (patch.object(bot,"CATALOG",source), patch.object(bot,"METADATA",meta),
                  patch.object(bot,"OUTPUT",cache), patch.object(bot,"exact_store_search",return_value=None) as search):
                bot.update(args)
                bot.update(args)
                search.assert_called_once()
            row=json.loads(cache.read_text(encoding="utf-8"))["games"]["roadcraft"]
            self.assertEqual(row["status"],"mismatch")
            self.assertEqual(row["invalid_steam_appid"],2104890)
            self.assertEqual(row["store_match_rule_version"],bot.STORE_MATCH_RULE_VERSION)

    def test_annotation_recovery_is_bounded(self):
        with tempfile.TemporaryDirectory() as root:
            folder=Path(root)
            source,meta,cache=[folder/n for n in ("games.json","meta.json","cache.json")]
            source.write_text(json.dumps({"games":[{"id":"annotated","title":"11F + Windows 7 Fix"},
                {"id":"unchanged","title":"Unknown Game"}]}),encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version":1,"games":{}}),encoding="utf-8")
            recent={"status":"no_match","store_match_rule_version":2,"store_lookup_checked_at":bot.iso(bot.utc_now())}
            cache.write_text(json.dumps({"rating_version":1,"games":{"annotated":recent,"unchanged":recent}}),encoding="utf-8")
            args=Namespace(resolve_limit=0,reviews_limit=0,fallback_limit=0,store_fallback_limit=1,pause=0,dry_run=False)
            with (patch.object(bot,"CATALOG",source),patch.object(bot,"METADATA",meta),
                  patch.object(bot,"OUTPUT",cache),patch.object(bot,"exact_store_search",return_value=None) as search):
                bot.update(args)
                bot.update(args)
                search.assert_called_once()
                self.assertEqual(search.call_args.args[0]["id"],"annotated")

    def test_strict_store_title_identity(self):
        cyberpunk = {
            "title": "Cyberpunk 2077: Ultimate Edition - v2.5 + DLCs",
        }
        self.assertIn("cyberpunk 2077", bot.game_title_variants(
            cyberpunk, {"canonical_title": "Cyberpunk 2077: Ultimate Edition"}))
        self.assertTrue(bot.store_verified(
            cyberpunk, {}, {"name": "Cyberpunk 2077", "type": "game"}))
        self.assertFalse(bot.store_verified(
            cyberpunk, {}, {"name": "Cyberpunk 2077: Phantom Liberty", "type": "dlc"}))
        self.assertFalse(bot.store_verified(
            cyberpunk, {}, {"name": "Cyberpunk 2078", "type": "game"}))

        wrong_qid = {"title": "Call of Duty: Modern Warfare II, v9.7 (Campaign)"}
        wrong_meta = {"canonical_title": "Call of Duty: Modern Warfare III"}
        self.assertNotIn("call of duty modern warfare iii",
                         bot.game_title_variants(wrong_qid, wrong_meta))
        self.assertFalse(bot.store_verified(wrong_qid, wrong_meta, {
            "name": "Call of Duty®: Modern Warfare® III", "type": "game"}))
        self.assertTrue(bot.store_verified(wrong_qid, wrong_meta, {
            "name": "Call of Duty®: Modern Warfare® II", "type": "game"}))
        self.assertTrue(bot.store_verified(
            {"title": "Disney Dreamlight Valley: Ultimate Edition - v1.26.1"},
            {}, {"name": "Disney Dreamlight Valley", "type": "game"}))
        self.assertTrue(bot.store_verified(
            {"title": "Dragonkin: The Banished - Blood Scales Edition, v1.2.64"},
            {"canonical_title": "Dragonkin: The Banished"},
            {"name": "Dragonkin: The Banished", "type": "game"}))
        self.assertTrue(bot.store_verified(
            {"title": "Talisman: Digital 5th Edition - Complete, Build 86150"},
            {"canonical_title": "Talisman: Digital 5th Edition"},
            {"name": "Talisman: Digital 5th Edition", "type": "game"}))
        self.assertTrue(bot.store_verified(
            {"title": "Screamer: Digital Deluxe Edition + 3 DLCs"},
            {"canonical_title": "Screamer"},
            {"name": "Screamer", "type": "game"}))
        self.assertTrue(bot.store_verified(
            {"title": "NBA 2K26: Superstar Edition - v5.0 + 22 DLCs"},
            {"canonical_title": "NBA 2K26"},
            {"name": "NBA 2K26", "type": "game"}))
        packaging_cases = [
            ("Two Point Campus: Brainy Bundle, v0.0.13 + 4 DLCs", "Two Point Campus"),
            ("Monster Hunter Wilds: Premium Deluxe Edition - v1.04", "Monster Hunter Wilds"),
            ("Wartales: The Mercenaries Edition, v1.0", "Wartales"),
            ("RUSHING BEAT X: Return Of Brawl Brothers + Bonus OST",
             "RUSHING BEAT X: Return Of Brawl Brothers"),
            ("Sid Meier's Civilization VII: Settler's Edition - v1.3",
             "Sid Meier's Civilization VII"),
            ("SONIC X SHADOW GENERATIONS: Digital Deluxe Upgrade - v1.10",
             "SONIC X SHADOW GENERATIONS"),
            ("Gecko Gods: Deluxe! - v2719", "Gecko Gods"),
            ("Age of Empires IV: Ultimate Bundle - v16.1",
             "Age of Empires IV: Anniversary Edition"),
        ]
        for title, steam_name in packaging_cases:
            with self.subTest(title=title):
                self.assertTrue(bot.store_verified(
                    {"title": title}, {"canonical_title": steam_name},
                    {"name": steam_name, "type": "game"}))
        self.assertFalse(bot.store_verified(
            {"title": "I Am Jesus Christ - v1.1.8"},
            {"canonical_title": "I Am Jesus Christ: Prologue"},
            {"name": "I Am Jesus Christ: Prologue", "type": "game"}))
        self.assertFalse(bot.store_verified(
            {"title": "Truck Mechanic: Dangerous Paths"},
            {"canonical_title": "Truck Mechanic: Dangerous Paths - Prologue"},
            {"name": "Truck Mechanic: Dangerous Paths - Prologue", "type": "game"}))
        self.assertFalse(bot.store_verified(
            {"title": "Talisman: Digital 5th Edition"},
            {}, {"name": "Talisman", "type": "game"}))
        additional = [
            ("Terraformers: Collection - v1.7 + 4 DLCs", "Terraformers", "Terraformers"),
            ("LEGO Batman: Legacy of the Dark Knight + 4 DLCs",
             "LEGO® Batman™: Legacy of the Dark Knight",
             "Lego Batman: Legacy of the Dark Knight"),
            ("Warhammer 40,000: Gladius - Complete Edition - v1.18",
             "Warhammer 40,000: Gladius - Relics of War",
             "Warhammer 40,000: Gladius - Relics of War"),
            ("Tavern Talk: Dragon's Hoard Edition, Build 22215664 + 8 DLCs",
             "Tavern Talk - A Cozy Visual Novel", "Tavern Talk"),
        ]
        for title, store_name, canonical in additional:
            with self.subTest(title=title):
                self.assertTrue(bot.store_verified(
                    {"title": title}, {"canonical_title": canonical},
                    {"name": store_name, "type": "game"}))
        for title, prologue in [
            ("Alchemist: Journey of the Soul", "Alchemist: Journey of the Soul Prologue"),
            ("Medieval Crafter: Blacksmith - v1.0", "Medieval Crafter: Blacksmith Prologue"),
        ]:
            with self.subTest(title=title):
                self.assertFalse(bot.store_verified(
                    {"title": title}, {"canonical_title": prologue},
                    {"name": prologue, "type": "game"}))

    def test_store_search_requires_unique_exact_name(self):
        sample = {"title": "Cyberpunk 2077: Ultimate Edition - v2.5"}
        with patch.object(bot, "get_json", return_value={"items": [
            {"id": 1091500, "name": "Cyberpunk 2077"},
            {"id": 2138330, "name": "Cyberpunk 2077: Phantom Liberty"},
        ]}):
            self.assertEqual(bot.exact_store_search(sample, {}), 1091500)
        with patch.object(bot, "get_json", return_value={"items": [
            {"id": 1091500, "name": "Cyberpunk 2077"},
            {"id": 2000000, "name": "Cyberpunk 2077"},
        ]}):
            self.assertIsNone(bot.exact_store_search(sample, {}))
        disney = {"title": "Disney Dreamlight Valley: Ultimate Edition - v1.26"}
        with patch.object(bot, "get_json", return_value={"items": [
            {"id": 1401590, "name": "Disney Dreamlight Valley"},
            {"id": 4127920, "name": "Disney Dreamlight Valley - Ultimate Edition"},
        ]}):
            self.assertEqual(bot.exact_store_search(disney, {}), 1401590)

    def test_wikidata_retry_after_maxlag(self):
        with patch.object(bot, "get_json", side_effect=[
            bot.Cooldown("maxlag"), bot.Cooldown("HTTP 429"), {"entities": {}}
        ]) as request, patch.object(bot.time, "sleep") as sleeper:
            result = bot.wikidata_with_retry(bot.WIKIDATA, {"action": "wbgetentities"})
            self.assertEqual(result, {"entities": {}})
            self.assertEqual(request.call_count, 3)
            self.assertEqual(sleeper.call_count, 2)

    def test_wrong_sequel_never_receives_ratings(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            source, meta, cache = [folder / name for name in
                                   ("games.json", "meta.json", "cache.json")]
            source.write_text(json.dumps({"games": [{
                "id": "cod-ii", "title": "Call of Duty: Modern Warfare II, v9.7",
                "post_date": "2026-11-01T00:00:00Z"}]}), encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version": 1, "games": {
                "cod-ii": {"canonical_title": "Call of Duty: Modern Warfare III",
                           "evidence_urls": ["https://www.wikidata.org/wiki/Q123"]}}}), encoding="utf-8")
            with patch.object(bot, "CATALOG", source), patch.object(bot, "METADATA", meta), \
                 patch.object(bot, "OUTPUT", cache), patch.object(bot, "wikidata_entities",
                     return_value={"Q123": entity(2519060)}), \
                 patch.object(bot, "store_details",
                     return_value={"type": "game", "name": "Call of Duty: Modern Warfare III"}), \
                 patch.object(bot, "collect_steam_reviews") as reviews:
                result = bot.update(Namespace(
                    resolve_limit=10, reviews_limit=10, fallback_limit=0,
                    store_fallback_limit=0, pause=0, dry_run=False))
            row = json.loads(cache.read_text(encoding="utf-8"))["games"]["cod-ii"]
            self.assertEqual(row["status"], "mismatch")
            self.assertEqual(row["invalid_steam_appid"], 2519060)
            self.assertNotIn("positive_percent", row)
            self.assertEqual(result["rated"], 0)
            reviews.assert_not_called()

    def test_exact_store_fallback_recovers_missing_wikidata_identifier(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            source, meta, cache = [folder / name for name in
                                   ("games.json", "meta.json", "cache.json")]
            source.write_text(json.dumps({"games": [{
                "id": "cyberpunk", "title": "Cyberpunk 2077: Ultimate Edition - v2.5",
                "post_date": "2026-11-01T00:00:00Z"}]}), encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version": 1, "games": {
                "cyberpunk": {"canonical_title": "Cyberpunk 2077: Ultimate Edition",
                              "evidence_urls": ["https://www.wikidata.org/wiki/Q456"]}}}), encoding="utf-8")
            review = {"status": "rated", "positive": 90, "negative": 10,
                      "total_reviews": 100, "positive_percent": 90,
                      "review_checked_at": bot.iso(bot.utc_now())}
            with patch.object(bot, "CATALOG", source), patch.object(bot, "METADATA", meta), \
                 patch.object(bot, "OUTPUT", cache), \
                 patch.object(bot, "wikidata_entities", return_value={}), \
                 patch.object(bot, "exact_store_search", return_value=1091500), \
                 patch.object(bot, "store_details",
                     return_value={"type": "game", "name": "Cyberpunk 2077"}), \
                 patch.object(bot, "collect_steam_reviews", return_value=review):
                result = bot.update(Namespace(
                    resolve_limit=10, reviews_limit=10, fallback_limit=0,
                    store_fallback_limit=1, pause=0, dry_run=False))
            row = json.loads(cache.read_text(encoding="utf-8"))["games"]["cyberpunk"]
            self.assertEqual(row["status"], "rated")
            self.assertEqual(row["steam_appid"], 1091500)
            self.assertEqual(row["resolution"], "steam_store_exact")
            self.assertEqual(result["rated"], 1)



    def test_redundant_cron_gate_only_skips_recent_schedules(self):
        with tempfile.TemporaryDirectory() as root:
            cache = Path(root) / "steam-ratings.json"
            now = datetime(2026, 11, 23, 10, 30, tzinfo=timezone.utc)
            cache.write_text(json.dumps({
                "generated_at": (now - timedelta(minutes=20)).isoformat()
            }), encoding="utf-8")
            self.assertFalse(cadence.should_run("schedule", cache, now))
            self.assertTrue(cadence.should_run("workflow_dispatch", cache, now))
            cache.write_text(json.dumps({
                "generated_at": (now - timedelta(minutes=42)).isoformat()
            }), encoding="utf-8")
            self.assertTrue(cadence.should_run("schedule", cache, now))
            cache.write_text("{invalid", encoding="utf-8")
            self.assertTrue(cadence.should_run("schedule", cache, now))

    def test_non_game_app_never_gets_score(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            source, meta, cache = [folder / name for name in
                                   ("games.json", "meta.json", "cache.json")]
            source.write_text(json.dumps({"games": [{
                "id": "expansion", "title": "Example Expansion",
                "post_date": "2026-11-01T00:00:00Z"}]}), encoding="utf-8")
            meta.write_text(json.dumps({"metadata_version": 1, "games": {
                "expansion": {"evidence_urls": ["https://www.wikidata.org/wiki/Q456"]}}}),
                encoding="utf-8")
            with patch.object(bot, "CATALOG", source), patch.object(bot, "METADATA", meta), \
                 patch.object(bot, "OUTPUT", cache), \
                 patch.object(bot, "wikidata_entities", return_value={"Q456": entity(555)}), \
                 patch.object(bot, "store_details",
                     return_value={"type": "dlc", "name": "Example Expansion"}), \
                 patch.object(bot, "collect_steam_reviews") as reviews:
                result = bot.update(Namespace(
                    resolve_limit=10, reviews_limit=10, fallback_limit=0,
                    store_fallback_limit=0, pause=0, dry_run=False))
            row = json.loads(cache.read_text(encoding="utf-8"))["games"]["expansion"]
            self.assertEqual(row["status"], "mismatch")
            self.assertEqual(result["mismatched"], 1)
            reviews.assert_not_called()


if __name__ == "__main__":
    unittest.main()
