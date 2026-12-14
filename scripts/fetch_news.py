#!/usr/bin/env python3
"""Récupère les actus du Grand Stade Hassan II (français et arabe) et écrit news.json.

Usage :
  python3 scripts/fetch_news.py                 # télécharge les deux flux, écrit news.json
  python3 scripts/fetch_news.py --fr a.xml --ar b.xml -o news.json   # depuis des fichiers
  python3 scripts/test_fetch_news.py            # lance les tests

Bibliothèque standard uniquement, pour tourner tel quel dans GitHub Actions.

Ce que fait le script, dans l'ordre :
 1. lit le flux Google Actualités de chaque langue ;
 2. écarte les titres hors sujet (voir KEYWORDS) ;
 3. reprend les articles déjà affichés que Google a sortis de son flux, pour que
    la liste ne perde pas une actu d'un passage à l'autre ;
 4. regroupe les articles qui racontent la même nouvelle : une ligne par nouvelle,
    celle du premier média à l'avoir publiée, les autres médias dans « others »,
    chacun avec le titre et le lien de son article ;
 5. écarte les nouvelles qui parlent du stade Hassan II de Fès, un autre stade ;
 6. garde les MAX_ITEMS nouvelles les plus récentes.

Si un flux ne répond pas, on garde les articles déjà présents pour cette langue.
Si les deux flux sont en panne en même temps, le script s'arrête avec un code d'erreur :
la mise à jour automatique réessaie, puis signale la panne.
Le fichier n'est réécrit que si la liste change : le workflow ne commite donc que
lorsqu'il y a du nouveau, et « updated » est la date de ce dernier changement.
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def feed(query, lang):
    q = urllib.parse.quote(f'"{query}"')
    return f"https://news.google.com/rss/search?q={q}&hl={lang}&gl=MA&ceid=MA:{lang}"


FEEDS = {
    "fr": feed("Grand Stade Hassan II", "fr"),
    "ar": feed("ملعب الحسن الثاني", "ar"),
}
MAX_ITEMS = 15

# Google cherche le nom du stade dans tout l'article : certains ne le citent qu'en
# passant (Bourse, intelligence artificielle…). On ne garde que les titres qui
# contiennent au moins un de ces mots. Français : mot entier, pluriel et accents
# ignorés. Arabe : le mot peut être collé à un préfixe (بالملعب، للمونديال).
KEYWORDS = {
    "fr": ("stade", "hassan", "mondial", "2030", "fifa", "coupe du monde", "finale",
           "benslimane", "chantier", "gradin", "siège", "tribune", "toiture", "pelouse",
           "enceinte", "gare", "tgv", "lgv", "lekjaa", "camp nou"),
    "ar": ("ملعب", "ملاعب", "الحسن", "مونديال", "كأس العالم", "2030", "فيفا", "نهائي",
           "بنسليمان", "ورش", "أشغال", "مدرجات", "مقاعد", "سقف", "الصرح", "لقجع"),
}
# « Chantier » ne suffit pas quand le titre nomme un autre chantier : « le chantier d'Al Mahaj
# Al Malaki », « le chantier du CHU d'Agadir ». On le reconnaît au nom propre qui suit, sauf
# Casablanca et El Mansouria, où se trouve le stade. Un autre mot-clé dans le titre le garde
# quand même.
OTHER_SITE = re.compile(r"(?i:\bchantiers?\s+(?:d[eu]s?\s+(?:l[ae]s?\s+|l['’]\s*)?|d['’]\s*))"
                        r"(?!Casablanca\b|(?:El\s+)?Mansouria\b)[A-ZÀ-Ý]")

# Le stade de Fès s'appelle aussi « Hassan II » : ses actus arrivent dans le flux arabe.
# Un titre qui cite Fès sans citer Benslimane ou Casablanca parle de l'autre stade.
HERE = {"fr": ("benslimane", "casablanca"), "ar": ("بنسليمان", "البيضاء")}
FES_AR = re.compile(r"[وبلف]?(?:ال)?فاس(?:ي|يه|يين)?")

# Regroupement : deux titres racontent la même nouvelle s'ils se ressemblent assez
# (THRESHOLD, de 0 à 1) et sont parus à WINDOW jours d'écart au plus. Deux titres
# presque identiques (NEAR) sont regroupés jusqu'à NEAR_WINDOW jours : c'est le même
# article republié. Réglages vérifiés sur 200 vrais titres (scripts/testdata) : de
# 0.25 à 1 les paires sont de vrais doublons, vers 0.20 ce sont des nouvelles
# différentes. Il faut aussi MIN_SHARED mots communs : avec deux seulement, une paire
# sur six était fausse. Mieux vaut laisser passer un doublon que fondre deux nouvelles.
THRESHOLD, WINDOW, MIN_SHARED = 0.30, 3, 3
NEAR, NEAR_WINDOW = 0.8, 10

# Petits mots, et mots présents dans presque tous les titres : ils ne disent rien
# de la nouvelle et ne comptent pas dans la comparaison.
_STOP = {
    "fr": """le la les un une des du de et a au aux en pour par sur dans avec apres avant sa son ses
             leur leurs ce cet cette ces qui que qu est sont se ne pas ou il elle ils elles on plus
             vers va ont d l s n c j y
             grand stade hassan ii mondial 2030 maroc marocain futur""",
    "ar": """في من الى على عن مع بعد قبل هو هي التي الذي او ثم ان ما هذا هذه بين
             ملعب الحسن الثاني الكبير مونديال 2030 المغرب""",
}


def fold(text):
    """Minuscules, sans accents ni signes diacritiques, lettres arabes unifiées."""
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.replace("ـ", "").replace("ى", "ي").replace("ة", "ه").replace("œ", "oe")


def words(text, lang):
    """Les mots d'un titre, ramenés à une forme comparable d'un titre à l'autre."""
    out = []
    for w in re.findall(r"\w+", fold(text)):
        if lang == "ar":
            for p in ("وال", "بال", "فال", "كال", "لل", "ال"):  # article et préfixes collés
                if w.startswith(p) and len(w) - len(p) >= 3:
                    w = w[len(p):]
                    break
            while len(w) >= 4 and w[0] in "وبل":
                w = w[1:]
        elif len(w) > 3 and w[-1] in "sx":  # pluriel
            w = w[:-1]
        out.append(w)
    return out


STOP = {lang: set(words(text, lang)) for lang, text in _STOP.items()}


def tokens(title, lang):
    """Les mots qui portent le sens du titre."""
    return {w for w in words(title, lang) if len(w) > 1 and w not in STOP[lang]}


def mentions(title, lang, terms):
    if lang == "ar":
        text = fold(title)
        return any(fold(t) in text for t in terms)
    text = " " + " ".join(words(title, lang)) + " "
    return any(" " + " ".join(words(t, lang)) + " " in text for t in terms)


def relevant(title, lang):
    terms = KEYWORDS[lang]
    if lang == "fr" and OTHER_SITE.search(title):
        terms = [t for t in terms if t != "chantier"]
    return mentions(title, lang, terms)


def other_stadium(title, lang):
    """Vrai si le titre parle du stade de Fès et non de celui de Benslimane."""
    raw = re.findall(r"\w+", fold(title))
    fes = any(FES_AR.fullmatch(w) for w in raw) if lang == "ar" else "fes" in raw
    return fes and not mentions(title, lang, HERE[lang])


def load(src):
    if src.startswith(("http://", "https://")):
        req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0 (actus-stade)"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    with open(src, "rb") as f:
        return f.read()


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def when(article):
    return datetime.strptime(article["date"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


SEP = r"\s+[-–—|]\s+"


_LATIN = str.maketrans({
    "ب": "b", "ت": "t", "ث": "t", "ج": "j", "ح": "h", "خ": "k", "د": "d", "ذ": "d",
    "ر": "r", "ز": "z", "س": "s", "ش": "s", "ص": "s", "ض": "d", "ط": "t", "ظ": "z",
    "ف": "f", "ق": "k", "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "غ": "g",
})


def consonants(name):
    """Les consonnes d'un nom, en lettres latines : « Telexpresse » et « تليكسبريس » donnent
    tous deux « tlksbrs ». Sert à reconnaître un même nom écrit dans les deux alphabets."""
    t = fold(name).translate(_LATIN)
    for a, b in (("x", "ks"), ("p", "b"), ("q", "k"), ("c", "k"), ("v", "f")):
        t = t.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^bdfghjklmnrstz0-9]", "", t))


def clean_title(title, source):
    """Google ajoute « - Nom du média » à la fin du titre, parfois suivi d'un slogan."""
    if not source:
        return title
    name = fold(source)
    # À chaque séparateur « - », « | »… : si la suite est le nom du média, ou commence
    # par lui (« - Médias24 - Numéro un de l'information… »), on coupe là.
    for sep in re.finditer(SEP, title):
        tail = fold(title[sep.end():])
        if sep.start() > 0 and name in (tail, re.split(SEP, tail)[0]):
            title = title[: sep.start()].strip()
            break
    # Certains sites finissent déjà leur titre par leur nom, écrit dans l'autre alphabet :
    # « … - تليكسبريس - Telexpresse ». Ce nom-là part aussi.
    seps = list(re.finditer(SEP, title))
    if seps and seps[-1].start() > 0:
        key = consonants(title[seps[-1].end():])
        if len(key) >= 3 and key == consonants(source):
            title = title[: seps[-1].start()].strip()
    return title


def short_name(source):
    """« Hespress Français - Actualités du Maroc » devient « Hespress Français »."""
    return re.split(SEP, source)[0].strip() or source


def parse(raw, lang, now=None):
    """Les articles du flux qui parlent du sujet, du plus récent au plus ancien."""
    now = now or datetime.now(timezone.utc)
    items, seen = [], set()
    for it in ET.fromstring(raw).iter("item"):
        src = it.find("source")
        source = (src.text or "").strip() if src is not None else ""
        title = clean_title((it.findtext("title") or "").strip(), source)
        link = (it.findtext("link") or "").strip()
        try:
            date = parsedate_to_datetime(it.findtext("pubDate"))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        # Une date dans le futur resterait bloquée en tête de liste : on l'ignore.
        if not title or not link or date > now + timedelta(days=1) or not relevant(title, lang):
            continue
        uid = hashlib.sha1(link.encode()).hexdigest()[:7]
        if uid in seen:
            continue
        seen.add(uid)
        items.append({"id": uid, "title": title, "source": short_name(source), "url": link,
                      "date": iso(date)})
    items.sort(key=lambda x: (x["date"], x["id"]), reverse=True)
    return items


def weights(token_sets):
    """Un mot rare dans l'ensemble des titres pèse plus lourd qu'un mot fréquent."""
    count = {}
    for toks in token_sets:
        for w in toks:
            count[w] = count.get(w, 0) + 1
    # Avec très peu de titres, tout mot partagé passerait pour « fréquent » : on fait
    # comme s'il y en avait au moins 30, et les mots pèsent alors presque autant.
    total = max(len(token_sets), 30)
    return {w: math.log(1 + total / c) for w, c in count.items()}


def similarity(a, b, weight):
    """De 0 (rien en commun) à 1 (mêmes mots). Il faut au moins deux mots communs."""
    shared = a & b
    if len(shared) < 2:
        return 0.0
    norm = math.sqrt(sum(weight[w] ** 2 for w in a) * sum(weight[w] ** 2 for w in b))
    return sum(weight[w] ** 2 for w in shared) / norm if norm else 0.0


def group(articles, lang, min_shared=MIN_SHARED):
    """Répartit les articles en nouvelles : une liste d'articles par nouvelle."""
    toks = [tokens(a["title"], lang) for a in articles]
    weight = weights(toks)
    dates = [when(a) for a in articles]
    parent = list(range(len(articles)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(articles)):
        for j in range(i + 1, len(articles)):
            gap = abs((dates[i] - dates[j]).total_seconds()) / 86400
            if gap > NEAR_WINDOW:
                continue
            s = similarity(toks[i], toks[j], weight)
            close = s >= THRESHOLD and gap <= WINDOW and len(toks[i] & toks[j]) >= min_shared
            if s >= NEAR or close:
                parent[find(j)] = find(i)
    out = {}
    for i, a in enumerate(articles):
        out.setdefault(find(i), []).append(a)
    return list(out.values())


def reprises(story):
    """Les autres médias déjà comptés pour une nouvelle : nom, et titre + lien s'ils sont connus.
    L'ancien format ne gardait que les noms ; ils restent comptés, sans lien."""
    out = []
    others = story.get("others")
    for o in others if isinstance(others, list) else []:
        if isinstance(o, str):
            o = {"source": o}
        if not isinstance(o, dict) or not isinstance(o.get("source"), str) or not o["source"]:
            continue
        entry = {"source": o["source"]}
        title, url = o.get("title"), o.get("url")
        if isinstance(title, str) and title and isinstance(url, str) and url.startswith("https://"):
            entry.update(title=title, url=url)
        out.append(entry)
    return out


def build(fresh, old, lang):
    """La liste à afficher, à partir des articles du flux et de la liste précédente."""
    pool = {a["id"]: dict(a) for a in fresh}
    for o in old:
        try:
            when(o)
            known = o["id"] in pool
            if not known and relevant(o["title"], lang) and o["url"]:
                pool[o["id"]] = {k: o[k] for k in ("id", "title", "source", "url", "date")}
                pool[o["id"]]["source"] = short_name(o["source"])
                # Un titre enregistré avant une amélioration du nettoyage en profite aussi.
                pool[o["id"]]["title"] = clean_title(o["title"], pool[o["id"]]["source"])
                known = True
        except (KeyError, TypeError, ValueError):
            continue  # ancienne entrée illisible : on l'oublie
        if known and reprises(o):
            pool[o["id"]]["others"] = reprises(o)
    shown = {o.get("id") for o in old if isinstance(o, dict)}

    # Le stade de Fès d'abord. Ses articles sont repris par des médias dont le titre dit
    # seulement « stade Hassan II » : on les reconnaît à leur ressemblance, ici avec une
    # règle large (deux mots communs suffisent), car afficher les travaux de Fès comme
    # ceux de Benslimane serait la pire erreur.
    kept = []
    for members in group(list(pool.values()), lang, min_shared=2):
        here = [a for a in members if not other_stadium(a["title"], lang)]
        if 2 * len(here) > len(members):
            kept += here

    stories = []
    for members in group(kept, lang):
        members.sort(key=lambda a: (a["date"], a["id"]))
        # La ligne affichée : celle qui l'était déjà, sinon le premier média à avoir publié.
        main = next((a for a in members if a["id"] in shown), members[0])
        # Les autres médias sur la même nouvelle, une ligne par média : ceux déjà comptés
        # gardent leur place et leur article, les nouveaux suivent dans l'ordre de parution.
        found = list(main.get("others", []))
        for a in members:
            if a is not main:
                found.append({"source": a["source"], "title": a["title"], "url": a["url"]})
                found += a.get("others", [])
        others = {}
        for o in found:
            name = o["source"]
            if not name or name == main["source"]:
                continue
            if name not in others or ("url" in o and "url" not in others[name]):
                others[name] = o
        story = {k: main[k] for k in ("id", "title", "source", "url", "date")}
        if others:
            story["others"] = list(others.values())
        stories.append(story)
    stories.sort(key=lambda s: (s["date"], s["id"]), reverse=True)
    return stories[:MAX_ITEMS]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default=os.path.join(ROOT, "news.json"))
    ap.add_argument("--fr", default=FEEDS["fr"], help="URL ou fichier du flux français")
    ap.add_argument("--ar", default=FEEDS["ar"], help="URL ou fichier du flux arabe")
    args = ap.parse_args(argv)

    try:
        with open(args.out, encoding="utf-8") as f:
            old = json.load(f)
        if not isinstance(old, dict):
            old = {}
    except (OSError, ValueError):
        old = {}

    data, down = {}, []
    for lang in ("fr", "ar"):
        before = old.get(lang) if isinstance(old.get(lang), list) else []
        try:
            fresh = parse(load(getattr(args, lang)), lang)
        except Exception as e:  # flux injoignable ou illisible : on garde l'existant
            print(f"[{lang}] flux indisponible ({e}), articles précédents conservés", file=sys.stderr)
            fresh = []
        # Un flux vide est traité comme une panne : on ne touche pas à la liste.
        if not fresh:
            down.append(lang)
        data[lang] = build(fresh, before, lang) if fresh else before

    if not data["fr"] and not data["ar"]:
        sys.exit("Aucun article : news.json n'est pas modifié.")
    # Un seul flux en panne n'empêche pas l'autre d'avancer. Les deux à la fois, on le signale.
    if len(down) == 2:
        sys.exit("Les deux flux sont indisponibles : news.json n'est pas modifié.")
    if data["fr"] == old.get("fr") and data["ar"] == old.get("ar"):
        print("Already up to date.")
        return

    out = {"updated": iso(datetime.now(timezone.utc)), "fr": data["fr"], "ar": data["ar"]}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"news.json : {len(out['fr'])} nouvelles FR, {len(out['ar'])} nouvelles AR")


if __name__ == "__main__":
    main()
