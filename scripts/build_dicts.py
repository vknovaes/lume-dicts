#!/usr/bin/env python3
"""
Builds immutable binary `.ldic` and `.ldic.gz` offline thesaurus packs for Lume
from official open-source Global WordNet LMF XML releases.

Zero external Python dependencies (uses stdlib only).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import struct
import tarfile
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / ".cache"
DIST_DIR = ROOT / "dist"
RELEASE_TAG = "v1"
REPO_SLUG = "vknovaes/lume-dicts"

MAGIC = b"LUMEDIC\x01"
HEADER_LEN = 16
INDEX_ENTRY_LEN = 12
FIELD_SEP = "\x1f"

SOURCES = {
    "oewn": {
        "filename": "english-wordnet-2026.xml.gz",
        "url": "https://github.com/globalwordnet/english-wordnet/releases/download/2026-edition/english-wordnet-2026.xml.gz",
    },
    "own-pt": {
        "filename": "own-pt-2026.04.07.tar.xz",
        "url": "https://github.com/own-pt/openWordnet-PT/releases/download/v1.1.0/own-pt-2026.04.07.tar.xz",
    },
    "omw-es": {
        "filename": "omw-es-2.0.tar.xz",
        "url": "https://github.com/omwn/omw-data/releases/download/v2.0/omw-es-2.0.tar.xz",
    },
    "omw-fr": {
        "filename": "omw-fr-2.0.tar.xz",
        "url": "https://github.com/omwn/omw-data/releases/download/v2.0/omw-fr-2.0.tar.xz",
    },
    "omw-it": {
        "filename": "omw-it-2.0.tar.xz",
        "url": "https://github.com/omwn/omw-data/releases/download/v2.0/omw-it-2.0.tar.xz",
    },
    "odenet": {
        "filename": "odenet-1.4.tar.xz",
        "url": "https://github.com/hdaSprachtechnologie/odenet/releases/download/v1.4/odenet-1.4.tar.xz",
    },
}

POS_LABELS = {
    "pt-br": {
        "n": "Substantivo",
        "v": "Verbo",
        "a": "Adjetivo",
        "s": "Adjetivo",
        "r": "Advérbio",
    },
    "en-us": {
        "n": "Noun",
        "v": "Verb",
        "a": "Adjective",
        "s": "Adjective",
        "r": "Adverb",
    },
    "en-uk": {
        "n": "Noun",
        "v": "Verb",
        "a": "Adjective",
        "s": "Adjective",
        "r": "Adverb",
    },
    "es": {
        "n": "Sustantivo",
        "v": "Verbo",
        "a": "Adjetivo",
        "s": "Adjetivo",
        "r": "Adverbio",
    },
    "fr": {
        "n": "Nom",
        "v": "Verbe",
        "a": "Adjectif",
        "s": "Adjectif",
        "r": "Adverbe",
    },
    "it": {
        "n": "Sostantivo",
        "v": "Verbo",
        "a": "Aggettivo",
        "s": "Aggettivo",
        "r": "Avverbio",
    },
    "de": {
        "n": "Substantiv",
        "v": "Verb",
        "a": "Adjektiv",
        "s": "Adjektiv",
        "r": "Adverb",
    },
}

# Exact char-for-char match with Rust `crate::editor::thesaurus::fold_key`
FOLD_TABLE = str.maketrans(
    {
        "á": "a", "à": "a", "â": "a", "ã": "a", "ä": "a",
        "é": "e", "è": "e", "ê": "e", "ë": "e",
        "í": "i", "ì": "i", "î": "i", "ï": "i",
        "ó": "o", "ò": "o", "ô": "o", "õ": "o", "ö": "o",
        "ú": "u", "ù": "u", "û": "u", "ü": "u",
        "ç": "c",
        "ñ": "n",
    }
)


def fold_key(text: str) -> str:
    return text.lower().translate(FOLD_TABLE)


def download_source(key: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    spec = SOURCES[key]
    dest = CACHE_DIR / spec["filename"]
    if dest.is_file() and dest.stat().st_size > 1024:
        print(f"[cache] {dest.name} ({dest.stat().st_size / 1e6:.2f} MB)")
        return dest
    print(f"[download] {spec['url']} -> {dest.name}")
    req = urllib.request.Request(
        spec["url"],
        headers={"User-Agent": "lume-dicts-builder/1.0"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
    print(f"[ok] {dest.name} ({dest.stat().st_size / 1e6:.2f} MB)")
    return dest


def open_lmf_xml_stream(archive_path: Path):
    """Yields (name, binary_stream) for every WN-LMF `.xml` inside a `.xml.gz` or `.tar.xz`."""
    name = archive_path.name
    if name.endswith(".xml.gz"):
        with gzip.open(archive_path, "rb") as f:
            yield (name[:-3], f)
    elif name.endswith(".tar.xz") or name.endswith(".tar.gz"):
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                base = os.path.basename(member.name)
                if (
                    member.isfile()
                    and base.endswith(".xml")
                    and not base.startswith(".")
                    and "__MACOSX" not in member.name
                ):
                    f = tf.extractfile(member)
                    if f is not None:
                        yield (member.name, f)
    else:
        with open(archive_path, "rb") as f:
            yield (name, f)


def strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def clean_lemma(raw: str) -> str:
    w = raw.strip().replace("_", " ")
    w = re.sub(r"\s+", " ", w)
    return w


def is_usable_word(word: str) -> bool:
    if not word or len(word) < 2 or len(word) > 48:
        return False
    # Skip multi-word idioms longer than 3 words or containing weird punctuation
    if word.count(" ") > 2:
        return False
    if any(ch in word for ch in ("\t", "\n", "\r", "|", "\x1f", "/", "\\", "(", ")", "[", "]")):
        return False
    # Must contain at least one alphabetic character
    return any(ch.isalpha() for ch in word)


def parse_wn_lmf(archive_path: Path):
    """
    Parses a Global WordNet LMF XML archive using streaming `iterparse` for low memory.
    Returns:
      synsets: dict[synset_id, {pos, ili, defs: list[str], lemmas: list[str], ant_synsets: set[str]}]
      sense_to_synset: dict[sense_id, synset_id]
      sense_to_lemma: dict[sense_id, str]
      sense_antonyms: list[(sense_id_a, sense_id_b)]
    """
    synsets: dict[str, dict] = {}
    sense_to_synset: dict[str, str] = {}
    sense_to_lemma: dict[str, str] = {}
    sense_antonyms: list[tuple[str, str]] = []

    for xml_name, stream in open_lmf_xml_stream(archive_path):
        print(f"  parsing {xml_name}...")
        cur_lemma: str | None = None
        cur_pos: str = ""
        cur_sense_id: str | None = None
        cur_synset_id: str | None = None

        context = ET.iterparse(stream, events=("start", "end"))
        for event, elem in context:
            tag = strip_ns(elem.tag)
            if event == "start":
                if tag == "LexicalEntry":
                    cur_lemma = None
                    cur_pos = ""
                elif tag == "Lemma":
                    cur_lemma = clean_lemma(elem.attrib.get("writtenForm", ""))
                    cur_pos = elem.attrib.get("partOfSpeech", "")
                elif tag == "Sense":
                    cur_sense_id = elem.attrib.get("id")
                    target_ss = elem.attrib.get("synset")
                    if cur_sense_id and target_ss:
                        sense_to_synset[cur_sense_id] = target_ss
                        if cur_lemma:
                            sense_to_lemma[cur_sense_id] = cur_lemma
                    if target_ss and cur_lemma:
                        ss = synsets.setdefault(
                            target_ss,
                            {"pos": cur_pos, "ili": "", "defs": [], "lemmas": [], "ant_synsets": set()},
                        )
                        if cur_pos and not ss["pos"]:
                            ss["pos"] = cur_pos
                        if cur_lemma not in ss["lemmas"]:
                            ss["lemmas"].append(cur_lemma)
                elif tag == "SenseRelation":
                    rel = elem.attrib.get("relType", "")
                    target = elem.attrib.get("target", "")
                    if rel == "antonym" and cur_sense_id and target:
                        sense_antonyms.append((cur_sense_id, target))
                elif tag == "Synset":
                    cur_synset_id = elem.attrib.get("id")
                    if cur_synset_id:
                        ss = synsets.setdefault(
                            cur_synset_id,
                            {"pos": "", "ili": "", "defs": [], "lemmas": [], "ant_synsets": set()},
                        )
                        pos = elem.attrib.get("partOfSpeech", "")
                        ili = elem.attrib.get("ili", "")
                        if pos:
                            ss["pos"] = pos
                        if ili and ili != "in":
                            ss["ili"] = ili
                elif tag == "SynsetRelation":
                    rel = elem.attrib.get("relType", "")
                    target = elem.attrib.get("target", "")
                    if rel == "antonym" and cur_synset_id and target:
                        synsets[cur_synset_id]["ant_synsets"].add(target)
            else:  # end
                if tag == "Definition" and cur_synset_id:
                    txt = (elem.text or "").strip()
                    txt = re.sub(r"\s+", " ", txt)
                    if txt and txt not in synsets[cur_synset_id]["defs"]:
                        synsets[cur_synset_id]["defs"].append(txt)
                elif tag == "Sense":
                    cur_sense_id = None
                elif tag == "Synset":
                    cur_synset_id = None
                if tag in ("LexicalEntry", "Synset"):
                    elem.clear()

    return synsets, sense_to_synset, sense_to_lemma, sense_antonyms


def build_ili_antonym_map(synsets, sense_to_synset, sense_antonyms) -> dict[str, set[str]]:
    """Builds a cross-lingual ILI -> set[antonym_ILI] map from OEWN."""
    ili_ants: dict[str, set[str]] = defaultdict(set)
    for ss_id, ss in synsets.items():
        ili = ss["ili"]
        if not ili:
            continue
        for ant_ss_id in ss["ant_synsets"]:
            ant_ili = synsets.get(ant_ss_id, {}).get("ili", "")
            if ant_ili and ant_ili != ili:
                ili_ants[ili].add(ant_ili)
                ili_ants[ant_ili].add(ili)
    for s_a, s_b in sense_antonyms:
        ss_a = sense_to_synset.get(s_a)
        ss_b = sense_to_synset.get(s_b)
        if not ss_a or not ss_b:
            continue
        ili_a = synsets.get(ss_a, {}).get("ili", "")
        ili_b = synsets.get(ss_b, {}).get("ili", "")
        if ili_a and ili_b and ili_a != ili_b:
            ili_ants[ili_a].add(ili_b)
            ili_ants[ili_b].add(ili_a)
    return ili_ants


# US -> UK systematic spelling pairs for generating EN-UK primary headwords & synonyms
US_TO_UK_EXACT = {
    "color": "colour", "colors": "colours", "colored": "coloured", "coloring": "colouring", "colorful": "colourful", "colorless": "colourless",
    "flavor": "flavour", "flavors": "flavours", "flavored": "flavoured", "flavoring": "flavouring", "flavorful": "flavourful",
    "honor": "honour", "honors": "honours", "honored": "honoured", "honoring": "honouring", "honorable": "honourable",
    "favor": "favour", "favors": "favours", "favored": "favoured", "favoring": "favouring", "favorite": "favourite", "favorable": "favourable",
    "behavior": "behaviour", "behaviors": "behaviours", "behavioral": "behavioural",
    "humor": "humour", "humors": "humours", "humored": "humoured", "humorous": "humorous",
    "neighbor": "neighbour", "neighbors": "neighbours", "neighborhood": "neighbourhood", "neighboring": "neighbouring",
    "labor": "labour", "labors": "labours", "labored": "laboured", "laborer": "labourer",
    "rumor": "rumour", "rumors": "rumours", "rumored": "rumoured",
    "vigor": "vigour", "rigor": "rigour", "valor": "valour", "splendor": "splendour", "odor": "odour",
    "harbor": "harbour", "parlor": "parlour", "savior": "saviour", "endeavor": "endeavour", "ardor": "ardour", "candor": "candour", "clamor": "clamour", "fervor": "fervour", "glamor": "glamour", "rancor": "rancour", "tumor": "tumour", "vapor": "vapour",
    "center": "centre", "centers": "centres", "centered": "centred", "centering": "centring",
    "theater": "theatre", "theaters": "theatres",
    "meter": "metre", "meters": "metres", "kilometer": "kilometre", "centimeter": "centimetre", "millimeter": "millimetre",
    "liter": "litre", "liters": "litres", "fiber": "fibre", "fibers": "fibres", "somber": "sombre", "sober": "sober", "specter": "spectre", "luster": "lustre", "caliber": "calibre", "meager": "meagre",
    "defense": "defence", "offense": "offence", "pretense": "pretence",
    "dialog": "dialogue", "catalog": "catalogue", "prolog": "prologue", "epilog": "epilogue", "monolog": "monologue", "analog": "analogue",
    "gray": "grey", "grays": "greys", "grayish": "greyish",
    "traveling": "travelling", "traveled": "travelled", "traveler": "traveller",
    "canceled": "cancelled", "canceling": "cancelling",
    "labeled": "labelled", "labeling": "labelling",
    "modeled": "modelled", "modeling": "modelling",
    "leveled": "levelled", "leveling": "levelling",
    "marveled": "marvelled", "marveling": "marvelling", "marvelous": "marvellous",
    "jewelry": "jewellery", "counselor": "counsellor", "fulfill": "fulfil", "skillful": "skilful", "willful": "wilful",
    "checkered": "chequered", "draft": "draught", "plow": "plough", "skeptic": "sceptic", "skeptical": "sceptical", "skepticism": "scepticism",
    "maneuver": "manoeuvre", "aluminum": "aluminium", "artifact": "artefact", "cozy": "cosy", "pajamas": "pyjamas",
    "mustache": "moustache", "omelet": "omelette", "tire": "tyre", "curb": "kerb", "aging": "ageing", "judgment": "judgement",
    "analyze": "analyse", "analyzed": "analysed", "analyzing": "analysing", "paralyze": "paralyse", "catalyze": "catalyse",
    "organize": "organise", "organized": "organised", "organizing": "organising", "organization": "organisation",
    "realize": "realise", "realized": "realised", "realizing": "realising", "realization": "realisation",
    "recognize": "recognise", "recognized": "recognised", "recognizing": "recognising",
    "apologize": "apologise", "criticize": "criticise", "emphasize": "emphasise", "memorize": "memorise",
    "summarize": "summarise", "utilize": "utilise", "visualize": "visualise", "characterize": "characterise",
    "specialize": "specialise", "symbolize": "symbolise", "stabilize": "stabilise", "normalize": "normalise",
    "minimize": "minimise", "maximize": "maximise", "optimize": "optimise", "prioritize": "prioritise",
    "fantasize": "fantasise", "dramatize": "dramatise", "harmonize": "harmonise", "modernize": "modernise",
    "civilize": "civilise", "civilization": "civilisation", "customize": "customise", "categorize": "categorise",
    "authorize": "authorise", "standardize": "standardise", "familiarize": "familiarise", "generalize": "generalise",
    "idealize": "idealise", "immortalize": "immortalise", "materialise": "materialise", "materialize": "materialise",
    "monopolize": "monopolise", "neutralize": "neutralise", "patronize": "patronise", "personalize": "personalise",
    "popularize": "popularise", "publicize": "publicise", "rationalize": "rationalise", "revolutionize": "revolutionise",
    "scrutinize": "scrutinise", "sensitize": "sensitise", "socialize": "socialise", "subsidize": "subsidise",
    "sympathize": "sympathise", "terrorize": "terrorise", "theorize": "theorise", "traumatize": "traumatise",
    "vandalize": "vandalise", "vitalize": "vitalise", "vocalize": "vocalise",
}


def to_uk_word(word: str) -> str:
    low = word.lower()
    if low in US_TO_UK_EXACT:
        uk = US_TO_UK_EXACT[low]
        if word[0].isupper():
            return uk.capitalize()
        return uk
    # Regular productive -ize / -ized / -izing / -ization (excluding seize/prize/size/capsize)
    if len(low) >= 6 and not low.endswith(("seize", "prize", "size", "capsize")):
        for suffix_us, suffix_uk in (
            ("ization", "isation"),
            ("izations", "isations"),
            ("izing", "ising"),
            ("ized", "ised"),
            ("izer", "iser"),
            ("izers", "isers"),
            ("izes", "ises"),
            ("ize", "ise"),
            ("yzing", "ysing"),
            ("yzed", "ysed"),
            ("yze", "yse"),
        ):
            if low.endswith(suffix_us):
                uk = word[: len(word) - len(suffix_us)] + suffix_uk
                return uk
    return word


def build_entries_from_lmf(
    lang: str,
    synsets,
    sense_to_synset,
    sense_to_lemma,
    sense_antonyms,
    ili_ants: dict[str, set[str]],
    uk_transform: bool = False,
) -> dict[str, dict]:
    """
    Aggregates synsets into word -> {word, definition, synonyms: list[str], antonyms: list[str]}.
    """
    pos_map = POS_LABELS.get(lang, POS_LABELS["en-us"])

    # Index synsets by ILI inside this language so we can resolve cross-lingual antonyms
    ili_to_lemmas: dict[str, list[str]] = defaultdict(list)
    for ss in synsets.values():
        ili = ss["ili"]
        if ili:
            for lem in ss["lemmas"]:
                if is_usable_word(lem):
                    ili_to_lemmas[ili].append(lem)

    # Direct sense-level antonyms mapped to lemma -> set[antonym_lemma]
    direct_antonyms: dict[str, set[str]] = defaultdict(set)
    for s_a, s_b in sense_antonyms:
        la = sense_to_lemma.get(s_a)
        lb = sense_to_lemma.get(s_b)
        if la and lb and is_usable_word(la) and is_usable_word(lb):
            direct_antonyms[fold_key(la)].add(lb)
            direct_antonyms[fold_key(lb)].add(la)

    # Aggregated per folded key
    word_map: dict[str, dict] = {}

    def ensure_entry(display_word: str) -> dict:
        k = fold_key(display_word)
        entry = word_map.get(k)
        if entry is None:
            entry = {
                "word": display_word,
                "defs": [],
                "pos": [],
                "syns": [],
                "syn_keys": set(),
                "ants": [],
                "ant_keys": set(),
            }
            word_map[k] = entry
        return entry

    def add_syn(entry: dict, cand: str, self_key: str):
        if not is_usable_word(cand):
            return
        ck = fold_key(cand)
        if ck == self_key or ck in entry["syn_keys"]:
            return
        if len(entry["syns"]) < 18:
            entry["syn_keys"].add(ck)
            entry["syns"].append(cand)

    def add_ant(entry: dict, cand: str, self_key: str):
        if not is_usable_word(cand):
            return
        ck = fold_key(cand)
        if ck == self_key or ck in entry["ant_keys"] or ck in entry["syn_keys"]:
            return
        if len(entry["ants"]) < 10:
            entry["ant_keys"].add(ck)
            entry["ants"].append(cand)

    for ss_id, ss in synsets.items():
        lemmas = [l for l in ss["lemmas"] if is_usable_word(l)]
        if not lemmas:
            continue

        if uk_transform:
            transformed = []
            seen_uk = set()
            for l in lemmas:
                uk = to_uk_word(l)
                if uk.lower() not in seen_uk:
                    seen_uk.add(uk.lower())
                    transformed.append(uk)
                if uk.lower() != l.lower() and l.lower() not in seen_uk:
                    seen_uk.add(l.lower())
                    transformed.append(l)
            lemmas = transformed

        pos_label = pos_map.get(ss["pos"], "")
        defs = ss["defs"]

        # Resolve synset-level + ILI-level antonyms
        ant_candidates: list[str] = []
        for ant_ss_id in ss["ant_synsets"]:
            for al in synsets.get(ant_ss_id, {}).get("lemmas", [])[:4]:
                ant_candidates.append(to_uk_word(al) if uk_transform else al)
        ili = ss["ili"]
        if ili and ili in ili_ants:
            for ant_ili in ili_ants[ili]:
                for al in ili_to_lemmas.get(ant_ili, [])[:3]:
                    ant_candidates.append(to_uk_word(al) if uk_transform else al)

        for lem in lemmas:
            k = fold_key(lem)
            entry = ensure_entry(lem)
            if pos_label and pos_label not in entry["pos"]:
                entry["pos"].append(pos_label)
            for d in defs:
                if len(entry["defs"]) < 2 and d not in entry["defs"]:
                    entry["defs"].append(d)
            for peer in lemmas:
                add_syn(entry, peer, k)
            for ant in ant_candidates:
                add_ant(entry, ant, k)
            for ant in direct_antonyms.get(k, ()):
                add_ant(entry, to_uk_word(ant) if uk_transform else ant, k)

    # Finalize clean definitions & drop entries that have neither definition nor synonyms/antonyms
    final_entries: dict[str, dict] = {}
    for k, e in word_map.items():
        if not e["defs"] and not e["syns"] and not e["ants"]:
            continue
        if e["defs"]:
            definition = "; ".join(e["defs"])
            if len(definition) > 220:
                definition = definition[:217].rstrip(" ;,.") + "…"
        else:
            pos_str = " / ".join(e["pos"][:2])
            if pos_str:
                definition = f"{pos_str}."
            else:
                definition = ""
        # Strip any control chars
        definition = definition.replace(FIELD_SEP, " ").replace("\n", " ").strip()
        final_entries[k] = {
            "word": e["word"],
            "definition": definition,
            "synonyms": e["syns"],
            "antonyms": e["ants"],
        }

    return final_entries


def extract_curated_pt_from_rust() -> dict[str, dict]:
    """
    Reads the curated high-quality literary PT-BR entries from Lume's own `thesaurus.rs`
    so our expanded PT-BR pack keeps handcrafted literary definitions at top priority.
    """
    rs_path = ROOT.parent / "lume" / "src" / "editor" / "thesaurus.rs"
    if not rs_path.is_file():
        return {}
    text = rs_path.read_text(encoding="utf-8")
    start = text.find("const BUILTIN_PT_BR")
    end = text.find("const BUILTIN_EN_US")
    if start < 0 or end < 0 or end <= start:
        return {}
    chunk = text[start:end]
    pattern = re.compile(
        r'\(\s*"([^"]+)",\s*"([^"]+)",\s*"([^"]*)",\s*"([^"]*)",?\s*\)'
    )
    curated: dict[str, dict] = {}
    for m in pattern.finditer(chunk):
        word = m.group(1)
        definition = m.group(2)
        syns = [s.strip() for s in m.group(3).split("|") if s.strip()]
        ants = [a.strip() for a in m.group(4).split("|") if a.strip()]
        curated[fold_key(word)] = {
            "word": word,
            "definition": definition,
            "synonyms": syns,
            "antonyms": ants,
        }
    print(f"  loaded {len(curated)} curated PT-BR literary entries from Lume")
    return curated


def merge_curated_on_top(base: dict[str, dict], curated: dict[str, dict]) -> dict[str, dict]:
    """Curated definitions win, and synonyms/antonyms from WordNet enrich them."""
    for k, cur in curated.items():
        if k in base:
            existing = base[k]
            merged_syns = list(cur["synonyms"])
            seen_s = {fold_key(s) for s in merged_syns}
            for s in existing["synonyms"]:
                sk = fold_key(s)
                if sk != k and sk not in seen_s and len(merged_syns) < 18:
                    seen_s.add(sk)
                    merged_syns.append(s)
            merged_ants = list(cur["antonyms"])
            seen_a = {fold_key(a) for a in merged_ants}
            for a in existing["antonyms"]:
                ak = fold_key(a)
                if ak != k and ak not in seen_a and ak not in seen_s and len(merged_ants) < 10:
                    seen_a.add(ak)
                    merged_ants.append(a)
            base[k] = {
                "word": cur["word"],
                "definition": cur["definition"],
                "synonyms": merged_syns,
                "antonyms": merged_ants,
            }
        else:
            base[k] = cur
    return base


def encode_ldic(entries_by_key: dict[str, dict]) -> bytes:
    """Encodes entries into Lume's exact `LUMEDIC\\x01` immutable mmap binary format."""
    sorted_keys = sorted(entries_by_key.keys())
    count = len(sorted_keys)
    data_start = HEADER_LEN + count * INDEX_ENTRY_LEN

    index_buf = bytearray()
    data_buf = bytearray()

    for key in sorted_keys:
        e = entries_by_key[key]
        key_bytes = key.encode("utf-8")[:65535]
        key_off = data_start + len(data_buf)
        key_len = len(key_bytes)
        data_buf.extend(key_bytes)

        rec_str = (
            f"{e['word']}{FIELD_SEP}{e['definition']}{FIELD_SEP}"
            f"{'|'.join(e['synonyms'])}{FIELD_SEP}{'|'.join(e['antonyms'])}"
        )
        rec_bytes = rec_str.encode("utf-8")[:65535]
        rec_off = data_start + len(data_buf)
        rec_len = len(rec_bytes)
        data_buf.extend(rec_bytes)

        index_buf.extend(struct.pack("<IHIH", key_off, key_len, rec_off, rec_len))

    out = bytearray(HEADER_LEN + len(index_buf) + len(data_buf))
    out[0:8] = MAGIC
    struct.pack_into("<II", out, 8, count, 0)
    out[HEADER_LEN : HEADER_LEN + len(index_buf)] = index_buf
    out[HEADER_LEN + len(index_buf) :] = data_buf
    return bytes(out)


def write_pack(
    lang: str,
    label: str,
    native_name: str,
    source_name: str,
    license_name: str,
    entries: dict[str, dict],
) -> dict:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    ldic_bytes = encode_ldic(entries)
    sha256_ldic = hashlib.sha256(ldic_bytes).hexdigest()

    gz_filename = f"thesaurus-{lang}.ldic.gz"
    gz_path = DIST_DIR / gz_filename
    buf = io.BytesIO()
    with gzip.GzipFile(filename=f"thesaurus-{lang}.ldic", mode="wb", fileobj=buf, compresslevel=9, mtime=0) as gz:
        gz.write(ldic_bytes)
    gz_bytes = buf.getvalue()
    gz_path.write_bytes(gz_bytes)
    sha256_gz = hashlib.sha256(gz_bytes).hexdigest()

    print(
        f"[pack] {lang:6s} -> {len(entries):6d} entries | "
        f"raw {len(ldic_bytes)/1e6:.2f} MB | gz {len(gz_bytes)/1e6:.2f} MB"
    )

    return {
        "lang": lang,
        "label": label,
        "native_name": native_name,
        "entries": len(entries),
        "compressed_bytes": len(gz_bytes),
        "uncompressed_bytes": len(ldic_bytes),
        "sha256_gz": sha256_gz,
        "sha256_ldic": sha256_ldic,
        "filename": gz_filename,
        "download_url": f"https://github.com/{REPO_SLUG}/releases/download/{RELEASE_TAG}/{gz_filename}",
        "source": source_name,
        "license": license_name,
    }


def main():
    paths = {k: download_source(k) for k in SOURCES}

    print("\n=== 1/7 & 2/7: Open English WordNet (en-us + en-uk) ===")
    en_ss, en_s2ss, en_s2l, en_sants = parse_wn_lmf(paths["oewn"])
    ili_ants = build_ili_antonym_map(en_ss, en_s2ss, en_sants)
    print(f"  extracted {len(ili_ants)} cross-lingual ILI antonym links")

    en_us_entries = build_entries_from_lmf("en-us", en_ss, en_s2ss, en_s2l, en_sants, ili_ants, uk_transform=False)
    en_uk_entries = build_entries_from_lmf("en-uk", en_ss, en_s2ss, en_s2l, en_sants, ili_ants, uk_transform=True)
    del en_ss, en_s2ss, en_s2l, en_sants

    packs = []

    print("\n=== 3/7: OpenWordnet-PT (pt-br) ===")
    pt_ss, pt_s2ss, pt_s2l, pt_sants = parse_wn_lmf(paths["own-pt"])
    pt_entries = build_entries_from_lmf("pt-br", pt_ss, pt_s2ss, pt_s2l, pt_sants, ili_ants)
    curated_pt = extract_curated_pt_from_rust()
    pt_entries = merge_curated_on_top(pt_entries, curated_pt)
    del pt_ss, pt_s2ss, pt_s2l, pt_sants
    packs.append(
        write_pack(
            "pt-br",
            "PT-BR",
            "Português (Brasil)",
            "OpenWordnet-PT v1.1.0 + Lume Editorial",
            "CC-BY 4.0",
            pt_entries,
        )
    )
    del pt_entries

    packs.append(
        write_pack(
            "en-us",
            "EN-US",
            "English (US)",
            "Open English WordNet 2026",
            "CC-BY 4.0",
            en_us_entries,
        )
    )
    del en_us_entries

    packs.append(
        write_pack(
            "en-uk",
            "EN-UK",
            "English (UK)",
            "Open English WordNet 2026 (UK)",
            "CC-BY 4.0",
            en_uk_entries,
        )
    )
    del en_uk_entries

    print("\n=== 4/7: OMW Spanish WordNet (es) ===")
    es_ss, es_s2ss, es_s2l, es_sants = parse_wn_lmf(paths["omw-es"])
    es_entries = build_entries_from_lmf("es", es_ss, es_s2ss, es_s2l, es_sants, ili_ants)
    del es_ss, es_s2ss, es_s2l, es_sants
    packs.append(
        write_pack(
            "es",
            "ES",
            "Español",
            "OMW / MCR Spanish WordNet 2.0",
            "CC-BY 3.0",
            es_entries,
        )
    )
    del es_entries

    print("\n=== 5/7: OMW French WordNet / WOLF (fr) ===")
    fr_ss, fr_s2ss, fr_s2l, fr_sants = parse_wn_lmf(paths["omw-fr"])
    fr_entries = build_entries_from_lmf("fr", fr_ss, fr_s2ss, fr_s2l, fr_sants, ili_ants)
    del fr_ss, fr_s2ss, fr_s2l, fr_sants
    packs.append(
        write_pack(
            "fr",
            "FR",
            "Français",
            "WOLF / OMW French WordNet 2.0",
            "CeCILL-C",
            fr_entries,
        )
    )
    del fr_entries

    print("\n=== 6/7: OMW Italian WordNet (it) ===")
    it_ss, it_s2ss, it_s2l, it_sants = parse_wn_lmf(paths["omw-it"])
    it_entries = build_entries_from_lmf("it", it_ss, it_s2ss, it_s2l, it_sants, ili_ants)
    del it_ss, it_s2ss, it_s2l, it_sants
    packs.append(
        write_pack(
            "it",
            "IT",
            "Italiano",
            "MultiWordNet / OMW Italian WordNet 2.0",
            "CC-BY 3.0",
            it_entries,
        )
    )
    del it_entries

    print("\n=== 7/7: OdeNet German WordNet (de) ===")
    de_ss, de_s2ss, de_s2l, de_sants = parse_wn_lmf(paths["odenet"])
    de_entries = build_entries_from_lmf("de", de_ss, de_s2ss, de_s2l, de_sants, ili_ants)
    del de_ss, de_s2ss, de_s2l, de_sants
    packs.append(
        write_pack(
            "de",
            "DE",
            "Deutsch",
            "OdeNet German WordNet 1.4",
            "CC-BY-SA 4.0",
            de_entries,
        )
    )
    del de_entries

    manifest = {
        "schema_version": 1,
        "release": RELEASE_TAG,
        "repo": REPO_SLUG,
        "packs": packs,
    }
    manifest_json = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    (DIST_DIR / "manifest.json").write_text(manifest_json, encoding="utf-8")
    (ROOT / "manifest.json").write_text(manifest_json, encoding="utf-8")

    sums = "\n".join(f"{p['sha256_gz']}  {p['filename']}" for p in packs) + "\n"
    (DIST_DIR / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    print("\n[done] Generated manifest.json and 7 .ldic.gz packs in dist/")


if __name__ == "__main__":
    main()
