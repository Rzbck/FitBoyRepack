"""Individually reviewed edition observations, bound to catalog title and AppID."""
import json
from datetime import datetime, timezone
from release_dates import normalize_date

def load_evidence(path):
    if not path.exists():return {}
    data=json.loads(path.read_text(encoding="utf-8"))
    if data.get("version")!=1 or not isinstance(data.get("games"),dict):
        raise ValueError("Invalid edition evidence")
    return data["games"]

def entry_for(game, evidence):
    entry=evidence.get(str(game.get("id")))
    if not isinstance(entry,dict) or entry.get("catalog_title")!=game.get("title"):
        return None
    if type(entry.get("appid")) is not int or entry["appid"]<=0:
        return None
    return entry

def confirmed(game,row,evidence):
    entry=entry_for(game,evidence)
    return bool(entry and row.get("steam_appid")==entry["appid"] and
        row.get("store_verified_at") and row.get("steam_store_name")==entry.get("store_name"))

def exclude_metadata(game,metadata,evidence):
    entry=entry_for(game,evidence)
    return bool(entry and metadata and entry.get("excluded_qid") and
                metadata.get("wikidata_id")==entry["excluded_qid"])

def import_observations(games,rows,evidence,now):
    count=0
    for game in games:
        entry=entry_for(game,evidence)
        gid=str(game["id"])
        row=rows.get(gid,{})
        if not entry or not row.get("store_verified_at") or row.get("steam_appid")!=entry.get("previous_appid") or row.get("steam_store_name")!=entry.get("previous_name"):
            continue
        if entry["appid"]==entry["previous_appid"] or not entry.get("store_name"):continue
        try:
            stamp=datetime.fromisoformat(entry["observed_at"].replace("Z","+00:00"))
            review=entry["reviews"]
            reviewed=datetime.fromisoformat(review["review_checked_at"].replace("Z","+00:00"))
            day=normalize_date(entry["release_date"])
            total=review["total_reviews"]; positive=review["positive"]; negative=review["negative"]
            if not (stamp.tzinfo and reviewed.tzinfo and reviewed<=stamp<=now and (now-stamp).days<7 and day and len(day)==10 and day<=stamp.date().isoformat()):continue
            if not all(type(x) is int and x>=0 for x in (total,positive,negative)) or positive+negative!=total:continue
            if review["status"]!=("rated" if total else "no_reviews"):continue
            if review["positive_percent"]!=(round(100*positive/total,1) if total else None):continue
        except (KeyError,TypeError,ValueError,AttributeError):
            continue
        rows[gid]={**{k:review[k] for k in ("status","positive","negative","total_reviews","positive_percent","review_checked_at")},
            "steam_appid":entry["appid"],"steam_store_name":entry["store_name"],
            "store_verified_at":entry["observed_at"],"lookup_checked_at":entry["observed_at"],
            "steam_release_appid":entry["appid"],"steam_release_date":day,
            "steam_release_checked_at":entry["observed_at"],
            "resolution":"reviewed_edition","previous_edition_appid":entry["previous_appid"]}
        count+=1
    return count
