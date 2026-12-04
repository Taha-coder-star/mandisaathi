"""Crop knowledge base search (onion Q&A agent, D-088; handoff T3.3). Postgres full-text search, no vectors, no LLM.

The farmer's words are normalised (gazetteer.norm), function words and the crop's own name dropped (they match every
passage), spelling variants mapped to the corpus spelling, then OR'd: ts_rank orders the passages that share any word.
"""
import functools

import psycopg

from mandi.gazetteer import norm, read

MIN_SCORE = 0.1  # shortcut: placeholder; the handler's cut-off, tuned in T6.3 on the dev list (never the eval set)

# Roman Urdu spelling variant -> the spelling the corpus keywords use (handoff R5)
SYNONYMS = {v: k for k, vs in {
    "keera": "keeray keeda keede kida kide keere keray kiray keerey",
    "thrips": "thrip thirps tharips threeps tirips",
    "paneeri": "paneri pneeri paniri panery paneree",
    "zakheera": "zakhira zakhirah zakheerah zakhera",
    "bimari": "beemari bemari bimaari bemaari",
    "pani": "paani",
    "aabpashi": "abpashi aabpashee",
    "kataai": "katai katayi kataee kaatna",
    "gandal": "gandel gandle gandla",
    "jari": "jarri jhari jaari",
    "khaad": "khad khaadh",
    "patte": "pattay pattey patay pattiyan",
    "peele": "peelay peeley pile peela peeli",
    "dhabbe": "dhabay dhabbay dhabe dhabba",
    "ganthi": "gaanth gathi ganthiyan gathiyan",
    "sarna": "sar sarr saran sad sadna",
    "galna": "gal gala gali galne",
    "muntaqli": "muntaqil muntaqal muntakli",
    "sukhana": "sukhaana sukhane",
}.items() for v in vs.split()}

STOP = frozenset(norm(w) for w in """mein main ma ka ki ke kya kia hai hain hy he se ko aur or kahan kab kaise kese kaisay kyun
    kyon kiun batao bata bataen bataein btao btain dikhao chahiye chahye karo kro karna kar karen karein karun krun karoon
    wala wali wale nahi nahin haan ji bhai sir mera meri mere hamari hamara humari paas aaj kal ye yeh woh wo is us iss uss
    par pe per rahi raha rahe rhi rha gaye gayi gaya gae hota hoti hote ho hon hun koi kuch apni apna apne fasal khet kisan plz please
    the a an in on of to for and what is are my me i how when why which should does can with it this that my crop field
    میں کا کی کے کیا ہے ہیں سے کو اور کب کیسے کیوں ہو رہا رہی رہے گئے گئی کوئی کچھ فصل کھیت""".split())


@functools.cache
def _crop_words(crop: str) -> frozenset[str]:
    c = read()["crops"][crop]
    return frozenset(norm(a) for a in (c["name_en"], c["name_ur"], *(a for g in c.get("aliases", {}).values() for a in g)))


def terms(text: str, crop: str = "ONION") -> list[str]:
    out: list[str] = []
    for t in norm(text).split():
        if t in STOP or t in _crop_words(crop):
            continue
        for w in (t, SYNONYMS.get(t)):
            if w and w not in out:
                out.append(w)
    return out


def search(conn: psycopg.Connection, text: str, crop: str = "ONION", limit: int = 3) -> list[tuple[str, float]]:
    """Top `limit` (chunk_id, score), best first; [] when no word matches. The caller applies MIN_SCORE."""
    if not (ts := terms(text, crop)):
        return []
    # websearch_to_tsquery never raises on odd input (farmer text); norm() already left letters and digits only
    return conn.execute(
        "SELECT id, ts_rank(tsv, q)::float8 FROM crop_kb_chunk, websearch_to_tsquery('simple', %s) q"
        " WHERE crop = %s AND tsv @@ q ORDER BY 2 DESC, id LIMIT %s",
        (" or ".join(ts), crop, limit)).fetchall()
