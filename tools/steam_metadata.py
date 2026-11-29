"""Structured, AppID-bound Steam observations; never overwrite Wikidata fields."""
import re
from datetime import datetime,timezone
from catalog_title import strip_annotations

FIELDS=("genres","developer","publisher","platforms")
# Conservative extra guard: if a distinct edition marker is missing, defer
# enrichment, not the existing review. Explicitly reviewed editions can pass.
_MARKERS=re.compile(r"\b(?:enhanced edition|definitive edition|rekindled edition|remaster(?:ed)?|remake|redux|reimagined|vr edition|director['’]?s cut|neogeo collection|revelator|prologue|demo)\b",re.I)

def markers(title):
    return {m.group().casefold().replace("remastered","remaster") for m in _MARKERS.finditer(strip_annotations(title).replace("\u2019","\u0027").replace("\u2018","\u0027"))}

def clean_values(values):
    if not isinstance(values,list):return []
    out=[]
    seen=set()
    for x in values:
        if not isinstance(x,str):continue
        v=" ".join(x.split())
        if not v or len(v)>180 or any(c in v for c in "<>") or re.fullmatch(r"Q\d+",v):continue
        if v.casefold() not in seen:
            out.append(v);seen.add(v.casefold())
    return out[:16]

def parse_store_fields(data):
    genres=data.get("genres")
    platforms=data.get("platforms")
    return {"genres":clean_values([v.get("description") for v in genres if isinstance(v,dict)] if isinstance(genres,list) else []),
        "developer":", ".join(clean_values(data.get("developers"))),
        "publisher":", ".join(clean_values(data.get("publishers"))),
        "platforms":[label for key,label in (("windows","Windows"),("mac","macOS"),("linux","Linux")) if isinstance(platforms,dict) and platforms.get(key) is True]}

def eligible(game,row,reviewed=False):
    return bool(row.get("store_verified_at") and row.get("status") in {"rated","pending","no_reviews","unavailable"}
        and type(row.get("steam_appid")) is int and row["steam_appid"]>0 and row.get("steam_store_name")
        and (reviewed or markers(game.get("title"))==markers(row["steam_store_name"])))

def observation(game,row,details,stamp,reviewed=False):
    if not eligible(game,row,reviewed) or details.get("type")!="game" or details.get("name")!=row.get("steam_store_name"):
        return False
    fields=details.get("metadata_fields")
    if not isinstance(fields,dict):return False
    prior=current_observation(game,row,reviewed)
    # A partial transient response should not erase an earlier valid field.
    if prior:
        fields={k:fields.get(k) or prior["fields"].get(k) for k in FIELDS}
    row["steam_metadata"]={"appid":row["steam_appid"],"store_name":row["steam_store_name"],
        "catalog_title":game["title"],"checked_at":stamp,"fields":fields}
    row.pop("steam_metadata_retry_at",None)
    return True

def current_observation(game,row,reviewed=False):
    data=row.get("steam_metadata")
    if not eligible(game,row,reviewed) or not isinstance(data,dict):return None
    if (data.get("appid")!=row["steam_appid"] or data.get("store_name")!=row["steam_store_name"]
        or data.get("catalog_title")!=game.get("title") or not isinstance(data.get("fields"),dict)):return None
    try:
        stamp=datetime.fromisoformat(data["checked_at"].replace("Z","+00:00"))
        if not stamp.tzinfo or stamp>datetime.now(timezone.utc):return None
    except (KeyError,ValueError,AttributeError,TypeError):return None
    return data

def merge(game,wiki,row,reviewed=False):
    data=current_observation(game,row,reviewed)
    if not data:return wiki,{}
    fields=data["fields"]
    additions={}
    for k in FIELDS:
        v=fields.get(k)
        if k in ("genres","platforms"):v=clean_values(v)
        else:v=", ".join(clean_values([v]))
        if v and not (wiki or {}).get(k):additions[k]=v
    if not additions:return wiki,{}
    out={**(wiki or {}),**additions}
    sources={k:"wikidata" for k in FIELDS if (wiki or {}).get(k)}
    sources.update({k:"steam" for k in additions})
    out["field_sources"]=sources
    out["steam_metadata_checked_at"]=data["checked_at"]
    out["evidence_urls"]=list(dict.fromkeys([*(out.get("evidence_urls") or []),
        f"https://store.steampowered.com/app/{row['steam_appid']}/"]))
    # Keep the Store link visible even when Wiki has several links.
    out["evidence_urls"]=out["evidence_urls"][:1]+[out["evidence_urls"][-1]] if len(out["evidence_urls"])>2 else out["evidence_urls"]
    return out,{k:"steam" for k in additions}
