"""Small persistent, AppID-bound lookup diagnostics."""
from datetime import datetime

STORE_UNAVAILABLE_DAYS=7

def wikidata_observation_kind(row):
    observation=row.get("wikidata_appid_observation")
    if not isinstance(observation,dict) or observation.get("verified_appid")!=row.get("steam_appid") or not row.get("store_verified_at"):
        return None
    kind=observation.get("kind")
    if kind in {"conflict","missing","multiple"}:
        return kind
    # Legacy nulls could mean either absence or several claims.
    return "conflict" if observation.get("candidate_appid") else "unclassified"

def store_retry_due(row,now):
    state=row.get("store_unavailable")
    if not isinstance(state,dict) or state.get("appid")!=row.get("steam_appid"):
        return True
    try:
        return (now-datetime.fromisoformat(state["checked_at"].replace("Z","+00:00"))).total_seconds()>=STORE_UNAVAILABLE_DAYS*86400
    except (KeyError,TypeError,ValueError,AttributeError):
        return True
