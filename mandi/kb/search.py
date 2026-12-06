"""Crop knowledge base search, CURATED level (onion Q&A agent, D-088, D-093 R1-CURATED; plan v3.1 Sec. 3.1-3.4).
Postgres full-text search over the Tier A passages, no vectors, no LLM.

expand(): the farmer's words are normalised (gazetteer.norm), crop names and aliases dropped (they never count as a
hit), then read longest-phrase-first against data/crop_kb/glossary.yaml: a glossary term (Roman Urdu spelling, Urdu
script or English) becomes one group holding every term of its concept(s); a word the glossary does not know is its own
group (plus its SYNONYMS spelling), a function word is dropped. So Urdu-script and English questions reach the Roman
Urdu passages, and every match comes from the farmer's own non-crop words.
keyword_tier_a(): ts_rank of all the groups OR'd ranks every passage (by matched groups, then ts_rank); the best safe,
on-topic passage is returned if it passes the strength rules, else None ("maloomat nahi": a weak best hit abstains,
it does not fall through to a weaker passage). Rules (tuned on the dev set only, R1.6):
- safety: a passage `is_safety` is never returned;
- topic: when the farmer's words name glossary topics, the passage's topic must be one of them (so "khaad kis waqt"
  (khaad_timing, no passage) abstains instead of taking the nutrition passage);
- strength: >= 2 matched groups, or 1 matched group that is a topic concept or a word of the farmer's own, never a
  general concept alone (leaf, yellow, spot, rot, bulb...);
- generic-word guard: a passage matched by one group only needs that group to be specific (it matches <= DF_MAX
  passages) or to cover >= COVER_MIN of the farmer's words, so one shared everyday word ("pani") is not an answer;
- score: ts_rank >= R_MIN.
R1-CURATED v2 (6 Dec, tuned on dev v1 + v2 only; handoffs/2026-12-05_D-093_draft.md): skel() spelling skeleton for glossary lookup;
phrase concepts that `also` search their base concepts; topic named by a multi-word term wins over a single word; topic_hints
(root + insect = maggot); "X ke baad Y" asks about Y; a fertiliser with a timing word looks for the khaad_timing passages first;
`off_*` concepts (recipe, health, history, business) abstain; the generic guard applies to `generic` concepts and unknown words
unless another group names the same topic.
"""
import functools
import re
from pathlib import Path

import psycopg
import yaml

from mandi.gazetteer import norm, read
from mandi.kb.safety import is_safety

GLOSSARY = Path(__file__).resolve().parents[2] / "data" / "crop_kb" / "glossary.yaml"
MAX_GROUPS = 20  # a long message stays one bounded query (each group is one tsquery per passage)
AFTER = re.compile(r" (?:ke baad|ke bad|کے بعد) ")
OFF_PREFIX = "off_"  # glossary concepts of questions that are not agronomy (v2): any one of them abstains
R_MIN = 0.05  # a floor under every dev answer (lowest 0.059 over the 27 passages); on dev the group rules decide
DF_MAX = 2  # a single-group hit must be specific (matches <= 2 passages: "gandal") ...
COVER_MIN = 0.5  # ... or explain >= half the farmer's words: "aabpashi kaise karein" yes, "aankhon mein pani ... aata" no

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
_SPELLINGS: dict[str, tuple[str, ...]] = {}
for _v, _k in SYNONYMS.items():
    _SPELLINGS[_k] = (*_SPELLINGS.get(_k, ()), _v)

def skel(tok: str) -> str:
    """A spelling-insensitive key for a Roman Urdu token (v2: farmers spell one word many ways): q->k, ee->i, oo->u, ay/ey->e,
    doubled letters once, -ein/-ain/-ayen endings alike, and in a word of 5+ letters a last vowel a/e/i alike ("nikalna",
    "nikalne"; "peela", "peele"). "paneeri" and "pneeri" stay apart: the glossary lists such spellings itself. Urdu script is
    left as is. Used only to look words up, never in a tsquery."""
    if not tok.isascii():
        return tok
    t = tok.replace("q", "k").replace("ee", "i").replace("oo", "u").replace("ay", "e").replace("ey", "e")
    t = re.sub(r"(.)\1+", r"\1", t)
    t = re.sub(r"(?:aein|aen|ein|ain)$", "en", t)  # sukhayein, sukhain, sukhaen -> sukhen
    return t[:-1] + "a" if len(t) >= 5 and t[-1] in "aei" else t


STOP = frozenset(skel(norm(w)) for w in """mein main ma ka ki ke kya kia hai hain hy he se ko aur or kahan kab kaise kese kaisay kyun
    kyon kiun batao bata bataen bataein btao btain dikhao chahiye chahye karo kro karna kar karen karein karun krun karoon
    wala wali wale nahi nahin haan ji bhai sir mera meri mere hamari hamara humari paas aaj kal ye yeh woh wo is us iss uss
    par pe per rahi raha rahe rhi rha gaye gayi gaya gae hota hoti hote ho hon hun koi kuch apni apna apne fasal khet kisan plz please
    the a an in on of to for and what is are my me i how when why which should does can with it this that my crop field
    so they them their do dont not be will would
    karne karni kijiye kijie sahi baad tak liye hua hui hue hona honi kiya kiye konsi konsa kaunsi kaunsa kon kis kuon
    tha thi the thay lag lage laga lagi aya aye ayi aa aati aata aate ata ati ate jata jati jate
    zyada bohat bahut thora thori bilkul abhi phir lekin magar to toh bhi hi hee ne ya yaa jab jahan
    کرنے کرنی سہی بعد تک لیے ہوا ہوئی ہوئے ہونا کیا کون کس تھا تھی تھے لگ لگا لگی بن آ آیا آئی آتا آتی آتے جاتا جاتی
    زیادہ بہت تھوڑا بھی ہی نے یا جب
    din dino hafta hafte haftay mahina mahine dafa dafah baar bar martaba saal ek si sa ke at apply applied get use need needs
    has have your from about into ok okay hello plz ji time waqt sakte sakta sakti sakun saku sakein skta skte
    ایک سی سا دن ہفتہ ہفتے مہینہ مہینے دفعہ بار مرتبہ سال
    میں کا کی کے کیا ہے ہیں سے کو اور کب کیسے کیوں ہو رہا رہی رہے گئے گئی کوئی کچھ فصل کھیت""".split())


# a question asking "when / at what stage" about a fertiliser is a khaad_timing question
TIMING = frozenset(map(skel, ("kab", "waqt", "wakt", "time", "stage", "marhala", "marhale", "marhalon", "when",
                              "کب", "وقت", "مرحلہ", "مرحلے", "مرحلوں")))


@functools.cache
def _crop_words(crop: str = "ONION") -> frozenset[str]:
    c = read()["crops"][crop]
    g = yaml.safe_load(GLOSSARY.read_text(encoding="utf-8"))["crop_aliases"].get(crop, [])
    return frozenset(skel(norm(a)) for a in (c["name_en"], c["name_ur"], *(a for v in c.get("aliases", {}).values() for a in v), *g))


@functools.cache
def _glossary() -> tuple[dict[tuple[str, ...], frozenset[str]], dict[str, str], dict[str, str | None]]:
    """(term tokens -> concept ids, concept id -> its websearch query, concept id -> topic), loaded once. A term with a
    crop name in it ("laal piyaz") is dropped, a one-word term that is a function word too."""
    terms: dict[tuple[str, ...], set[str]] = {}
    query, topic, also = {}, {}, {}
    concepts = yaml.safe_load(GLOSSARY.read_text(encoding="utf-8"))["concepts"]
    for c in concepts:
        q = []
        for t in (*c["en"], *c["ru"], *c["ur"]):
            raw = tuple(norm(t).split())
            toks = tuple(map(skel, raw))
            if not toks or set(toks) & _crop_words() or (len(toks) == 1 and toks[0] in STOP):
                continue
            terms.setdefault(toks, set()).add(c["id"])
            q.append(raw[0] if len(raw) == 1 else f'"{" ".join(raw)}"')  # a phrase matches as a phrase (the corpus spelling)
        query[c["id"]], topic[c["id"]] = " or ".join(dict.fromkeys(q)), c["topic"]
        also[c["id"]] = c.get("also", [])
    for cid, others in also.items():  # v2: a phrase concept also searches the words of its base concepts ("kab khodni" -> harvest)
        query[cid] = " or ".join(dict.fromkeys([query[cid], *(query[o] for o in others)]))
    return {k: frozenset(v) for k, v in terms.items()}, query, topic


def expand(text: str) -> tuple[list[tuple[str, frozenset[str], int]], int]:
    """(groups, words) of _expand."""
    return _expand(text)[:2]


@functools.cache
def _generic() -> frozenset[str]:
    """Concepts flagged `generic` in the glossary: a topic concept whose words are everyday ("pani", "store"), so a single
    group of it must still pass the DF / cover guard."""
    return frozenset(c["id"] for c in yaml.safe_load(GLOSSARY.read_text(encoding="utf-8"))["concepts"] if c.get("generic"))


@functools.cache
def _hints() -> tuple[dict, ...]:
    return tuple(yaml.safe_load(GLOSSARY.read_text(encoding="utf-8")).get("topic_hints", ()))


def _expand(text: str) -> tuple[list[tuple[str, frozenset[str], int]], int, set[str]]:
    """(groups, the farmer's distinct content-word count, the queries of the groups a multi-word term matched).
    A group is (websearch query, concept ids, distinct content words
    it covers); no concept = a word the glossary does not know. Longest glossary term first; a one-word term of 5+ letters
    also matches as a prefix ("bimariyon"). One concept (or one unknown word, any spelling) is one group however often it
    is said, so "patte patte" or "pani paani" never counts as two matches. At most MAX_GROUPS groups."""
    terms, query, _ = _glossary()
    raw = [t for t in norm(text).split() if skel(t) not in _crop_words()]
    toks = list(map(skel, raw))
    longest = max(map(len, terms))
    merged: dict[frozenset[str] | str, tuple[set[str], frozenset[str]]] = {}
    phrased: set[frozenset[str] | str] = set()
    i = 0
    while i < len(toks):
        k = next((k for k in range(min(longest, len(toks) - i), 0, -1) if tuple(toks[i:i + k]) in terms), 0)
        if k:
            cs = terms[tuple(toks[i:i + k])]
        elif toks[i] in STOP:
            i += 1
            continue
        else:
            # a one-word term of 5+ letters also as a prefix ("bimariyon"); its folded last vowel is not part of the stem
            k, cs = 1, frozenset().union(*(v for t, v in terms.items() if len(t) == 1 and len(t[0]) >= 5
                                           and toks[i].startswith(t[0][:-1] if t[0][-1] == "a" else t[0])))
        # the farmer's own words stay, one spelling each
        own = {SYNONYMS.get(t, t) for t, s_ in zip(raw[i:i + k], toks[i:i + k], strict=True) if s_ not in STOP}
        key = cs or next(iter(own))
        if key in merged or len(merged) < MAX_GROUPS:
            merged.setdefault(key, (set(), cs))[0].update(own)
            if k > 1:
                phrased.add(key)
        i += k
    groups = [(" or ".join(dict.fromkeys([*(query[c] for c in sorted(cs)), *sorted(w for o in own
                                                                                     for w in (o, *_SPELLINGS.get(o, ())))])),
               cs, len(own)) for own, cs in merged.values()]
    return (groups, len(set().union(*(own for own, _ in merged.values()))) if merged else 0,
            {g[0] for key, g in zip(merged, groups, strict=True) if key in phrased})


def rank(conn: psycopg.Connection, text: str, crop: str = "ONION") -> list[tuple[str, float, int]]:
    """Every passage some group matches, as (chunk_id, ts_rank, matched groups), best first; no rule applied."""
    return [(cid, s, len(m)) for cid, s, m, _t, _x in _ranked(conn, text, crop)[0]]


def _ranked(conn, text: str, crop: str):
    groups, words, phrased = _expand(text)
    groups = [g for g in groups if g[0]]
    if not groups:
        return [], groups, words, {}, set()
    qs = [g[0] for g in groups]
    hit = ", ".join(["tsv @@ websearch_to_tsquery('simple', %s)"] * len(qs))
    # websearch_to_tsquery never raises on odd input (farmer text); norm() already left letters and digits only
    rows = conn.execute(f"SELECT id, topic, text, ts_rank(tsv, websearch_to_tsquery('simple', %s))::float8, {hit}"
                        " FROM crop_kb_chunk WHERE crop = %s", (" or ".join(qs), *qs, crop)).fetchall()
    out = [(r[0], r[3], [g for g, h in zip(groups, r[4:], strict=True) if h], r[1], r[2]) for r in rows]
    out = [o for o in out if o[2]]
    out.sort(key=lambda o: (-len(o[2]), -o[1], o[0]))
    df = {g[0]: sum(g in o[2] for o in out) for g in groups}  # how many passages each group matches
    return out, groups, words, df, phrased


def _named(groups, phrased: set[str]) -> set[str]:
    """The topics the farmer's words name; a topic named by a multi-word term ("pani kitne din baad") outranks one named by a
    single word ("lagana")."""
    topic = _glossary()[2]
    return ({topic[c] for q, cs, _n in groups for c in cs if topic[c] and q in phrased}
            or {topic[c] for _q, cs, _n in groups for c in cs if topic[c]})


def _pick(ranked, groups, df, words: int, names: set[str]) -> tuple[bool, tuple[str, float] | None]:
    """(found, answer): the best safe passage of the named topics decides; found is False when none of them is ranked."""
    topic = _glossary()[2]
    for cid, s, matched, ptopic, ptext in ranked:
        if is_safety(ptext) or (names and ptopic not in names):
            continue
        g = matched[0]
        # a group of a topic concept is evidence by itself. A word the glossary does not know, or a generic concept ("pani"), must
        # be specific (<= DF_MAX passages), or explain >= COVER_MIN of the farmer's words, or be backed by another group naming
        # the same topic ("storage" + "kitne mahine")
        strong = not g[1] or any(topic[c] for c in g[1])  # never a general concept alone (leaf, yellow, spot, rot, bulb)
        topical = any(topic[c] and c not in _generic() for c in g[1])
        backed = bool(g[1]) and any(topic[c] == ptopic for gg in groups if gg is not g for c in gg[1])
        ok = len(matched) >= 2 or (strong and (topical or backed or df[g[0]] <= DF_MAX or g[2] >= COVER_MIN * words))
        return True, ((cid, s) if ok and s >= R_MIN else None)
    return False, None


def keyword_tier_a(conn: psycopg.Connection, text: str, crop: str = "ONION") -> tuple[str, float] | None:
    """The passage to send, (chunk_id, ts_rank), or None for "maloomat nahi" (the module's rules)."""
    ranked, groups, words, df, phrased = _ranked(conn, text, crop)
    if any(c.startswith(OFF_PREFIX) for _q, cs, _n in groups for c in cs):
        return None  # onion-related but not agronomy (recipe, health, history, business): "maloomat nahi", never a passage
    named = _named(groups, phrased)
    present = {c for _q, cs, _n in groups for c in cs}
    for h in _hints():  # two concepts together mean one topic: a root + an insect word is the maggot, not basal rot
        if set(h["all"]) <= present and not set(h.get("none", ())) & present:
            named = {h["topic"]}
    # "X ke baad Y" asks about Y: "khodne ke baad sukhane" is curing, not harvest
    if m := AFTER.search(padded := f" {norm(text)} "):
        tail = _expand(padded[m.end():])
        named = named & _named(tail[0], tail[2]) or named
    if "nutrition" in named and {skel(t) for t in norm(text).split()} & TIMING:
        # "urea kab / kis waqt / kis stage par": the fertiliser-timing passages first (searched with the fertiliser word too)
        r2, g2, _w, df2, _p = _ranked(conn, f"{text} khaad", crop)
        found, hit = _pick(r2, g2, df2, _w, {"khaad_timing"})
        if found:
            return hit
    return _pick(ranked, groups, df, words, named)[1]
