#!/usr/bin/env python3
"""Tests de fetch_news.py.

  python3 scripts/test_fetch_news.py

Bibliothèque standard uniquement, aucun accès au réseau. Les tests « vrais titres »
rejouent les deux flux Google Actualités du 13 décembre 2026, gardés dans
scripts/testdata/ (titres, médias et dates, sans les liens).
"""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fetch_news as fn  # noqa: E402

NOW = datetime(2026, 12, 13, 23, 0, tzinfo=timezone.utc)
with open(os.path.join(HERE, "testdata", "flux-2026-12-13.json"), encoding="utf-8") as f:
    REAL = json.load(f)


def ago(days, hours=0):
    return NOW - timedelta(days=days, hours=hours)


def rss(rows, raw=False):
    """Un flux comme celui de Google. rows : (titre, média, date).
    raw=True : le titre contient déjà « - média », comme dans les vrais flux."""
    items = []
    for title, source, date in rows:
        if isinstance(date, datetime):
            date = format_datetime(date)
        full = title if raw or not source else f"{title} - {source}"
        link = "https://news.example/" + hashlib.md5((title + source).encode()).hexdigest()
        items.append(f"<item><title>{escape(full)}</title><link>{link}</link>"
                     f"<pubDate>{date}</pubDate><source url=\"https://x.example\">{escape(source)}</source></item>")
    return ("<?xml version='1.0' encoding='UTF-8'?><rss version='2.0'><channel><title>t</title>"
            + "".join(items) + "</channel></rss>").encode("utf-8")


def stories(rows, lang="fr", old=()):
    return fn.build(fn.parse(rss(rows), lang, NOW), list(old), lang)


def titles(items):
    return [i["title"] for i in items]


def names(story):
    """Les autres médias comptés sur une nouvelle."""
    return [o["source"] for o in story.get("others", [])]


def group_with(groups, needle):
    found = [g for g in groups if any(needle in a["title"] for a in g)]
    assert len(found) == 1, f"{needle!r} : {len(found)} groupes"
    return found[0]


IBC_1 = ("Mondial 2030: après le Grand Stade Hassan II, l’IBC de Casablanca inquiète l’Espagne", "Le360 Sport")
IBC_2 = ("Mondial 2030 : après le Grand Stade Hassan II, l’IBC de Casablanca met l’Espagne sous pression", "RADIOMARS")
OTIS_1 = ("Grand Stade Hassan II : Otis retenu pour installer 125 équipements de mobilité", "Lebrief")
OTIS_2 = ("Grand Stade Hassan II: Otis fournira 125 équipements pour assurer les déplacements des spectateurs", "La Releve.ma")
PELOUSE = ("Grand Stade Hassan II : Le marché de la pelouse attribué pour 92,5 MDH", "La Vie éco")
TOITURE = ("Un géant d’acier de 160 tonnes propulse le chantier du Grand Stade Hassan II vers les sommets", "Medias24")
CAMP_NOU_1 = ("شركة إسبانية جهزت «كامب نو» تظفر بصفقة مقاعد ملعب الحسن الثاني", "Attasiaa")
CAMP_NOU_2 = ("شركة إسبانية جهزت \"كامب نو\" تظفر بصفقة مقاعد ملعب الحسن الثاني", "Hespress")


class Nettoyage(unittest.TestCase):
    def test_retire_le_nom_du_media(self):
        cases = [
            ("Le chantier avance - Medias24", "Medias24", "Le chantier avance"),
            ("Le chantier avance | L'observateur", "L'observateur", "Le chantier avance"),
            ("Le chantier vu de nuit - Médias24 - Numéro un de l'information économique marocaine",
             "Medias24", "Le chantier vu de nuit"),
            ("La future gare - Hespress Français - Actualités du Maroc",
             "Hespress Français - Actualités du Maroc", "La future gare"),
            ("Benslimane - Casablanca : le TGV avance - Le Matin", "Le Matin", "Benslimane - Casablanca : le TGV avance"),
        ]
        for title, source, want in cases:
            self.assertEqual(fn.clean_title(title, source), want)

    def test_ne_coupe_pas_sans_raison(self):
        self.assertEqual(fn.clean_title("Benslimane - Casablanca en TGV", "Le Matin"), "Benslimane - Casablanca en TGV")
        self.assertEqual(fn.clean_title("Titre - Medias24", ""), "Titre - Medias24")
        self.assertEqual(fn.clean_title("Medias24 - le chantier avance", "Medias24"), "Medias24 - le chantier avance")

    def test_nom_du_media_dans_l_autre_alphabet(self):
        # Le site finit son titre par son nom en arabe, puis Google ajoute le sien en lettres latines.
        cases = [
            ("ملعب الحسن الثاني يربك الحسابات الإسبانية - تليكسبريس - Telexpresse", "Telexpresse",
             "ملعب الحسن الثاني يربك الحسابات الإسبانية"),
            ("أشغال الملعب تتقدم | هسبريس - Hespress", "Hespress", "أشغال الملعب تتقدم"),
        ]
        for title, source, want in cases:
            self.assertEqual(fn.clean_title(title, source), want)
        self.assertEqual(fn.consonants("Telexpresse"), fn.consonants("تليكسبريس"))
        # Un dernier morceau qui n'est pas le nom du média reste en place.
        for title, source in [
            ("نهائي الأحلام: المغرب - إسبانيا - Telexpresse", "Telexpresse"),
            ("مستجدات مشروع الملعب – الرياضة - Anbaetv", "Anbaetv"),
            ("Grand Stade Hassan II — Un marché de 285 millions de dirhams - Industrie du Maroc", "Industrie du Maroc"),
            ("Mondial 2030 : Maroc - Espagne - Le360", "Le360"),
        ]:
            self.assertEqual(fn.clean_title(title, source), title[: title.rindex(" - ")])

    def test_titre_deja_affiche_nettoye_aussi(self):
        # L'article a quitté le flux : il est repris de la liste précédente, avec son titre remis au propre.
        old = [{"id": "a0420ad", "title": "ملعب الحسن الثاني يربك الحسابات الإسبانية - تليكسبريس",
                "source": "Telexpresse", "url": "https://example.com/a", "date": "2026-12-10T16:15:00Z"},
               {"id": "b7060e8", "title": "Benslimane - Casablanca : le TGV avance", "source": "Le Matin",
                "url": "https://example.com/b", "date": "2026-12-09T10:00:00Z"}]
        self.assertEqual(titles(fn.build([], old[:1], "ar")), ["ملعب الحسن الثاني يربك الحسابات الإسبانية"])
        self.assertEqual(titles(fn.build([], old[1:], "fr")), ["Benslimane - Casablanca : le TGV avance"])

    def test_nom_court(self):
        self.assertEqual(fn.short_name("Hespress Français - Actualités du Maroc"), "Hespress Français")
        self.assertEqual(fn.short_name("Hespress - هسبريس جريدة إلكترونية مغربية"), "Hespress")
        self.assertEqual(fn.short_name("Al-Ahram"), "Al-Ahram")
        self.assertEqual(fn.short_name("Medias24"), "Medias24")

    def test_mots_comparables(self):
        self.assertEqual(fn.words("Les GRADINS équipés", "fr"), ["les", "gradin", "equipe"])
        # article, préfixes collés et variantes d'écriture ramenés à la même forme
        self.assertEqual(fn.words("بالملعب", "ar"), fn.words("الملعب", "ar"))
        self.assertEqual(fn.words("ببنسليمان", "ar"), fn.words("بنسليمان", "ar"))
        self.assertEqual(fn.words("البناء", "ar"), fn.words("بناء", "ar"))
        self.assertEqual(fn.words("أشغال", "ar"), fn.words("اشغال", "ar"))


class Filtre(unittest.TestCase):
    def test_francais_garde(self):
        for t in [
            "Un géant d’acier de 160 tonnes propulse le chantier vers les sommets",
            "Après avoir installé 60 000 sièges au Camp Nou, cette entreprise espagnole s'attaque au géant marocain",
            "Descendre de l'avion à Casablanca et prendre directement le TGV : le projet marocain avance",
            "Les stades du royaume en chantier",
            "Lekjaa dévoile le calendrier",
            "L'Espagne veut garder la finale",
        ]:
            self.assertTrue(fn.relevant(t, "fr"), t)

    def test_francais_ecarte(self):
        for t in [
            "L’intelligence artificielle au Maroc : entre transformation des secteurs et impératif d’encadrement",
            "MASTERCARD : Au service d’une économie toujours plus digitale et connectée | Face à l’Expert",
            "Bourse de Casablanca : TGCC termine en hausse",
            "La cigarette électronique bientôt taxée",  # « gare » n'est pas un mot de ce titre
            "Finalement, le budget est adopté",  # « finale » non plus
        ]:
            self.assertFalse(fn.relevant(t, "fr"), t)

    def test_autre_chantier_ecarte(self):
        for t in [
            "Casablanca : les travaux avancent sur le chantier d’Al Mahaj Al Malaki",
            "Le chantier du CHU d'Agadir entre dans sa dernière phase",
            "Visite du chantier de la Tour Mohammed VI",
            "Chantier d'Al Mahaj Al Malaki : la première tranche livrée",
        ]:
            self.assertFalse(fn.relevant(t, "fr"), t)
        # Le nom qui suit est celui du stade ou de son lieu, ou un autre mot-clé est là : on garde.
        for t in [
            "Le chantier du Grand Stade Hassan II change d'échelle",
            "Le chantier de Benslimane vu du ciel",
            "Le chantier de Casablanca impressionne la FIFA",
            "Le chantier de Casablanca avance à grands pas",
            "Le chantier du siècle prend forme",
            "Chantier d'El Mansouria : visite des élus",
            "Les stades du royaume en chantier",
        ]:
            self.assertTrue(fn.relevant(t, "fr"), t)

    def test_arabe_garde(self):
        for t in [
            "لقجع يكشف موعد اكتمال أضخم مشاريع المغرب الرياضية",
            "الصرح يكشف ملامحه الكبرى",
            "وفد الفيفا ينبهر بالملعب",
            "شركة إسبانية تفوز بصفقة تجهيز المدرجات",
        ]:
            self.assertTrue(fn.relevant(t, "ar"), t)

    def test_arabe_ecarte(self):
        for t in ["الذكاء الاصطناعي في المغرب: بين التحول والتأطير", "بورصة الدار البيضاء تغلق على ارتفاع"]:
            self.assertFalse(fn.relevant(t, "ar"), t)


class AutreStade(unittest.TestCase):
    def test_fes(self):
        for lang, t in [
            ("fr", "Stade Hassan II de Fès : les gros œuvres s'achèvent fin novembre"),
            ("ar", "ملعب الحسن الثاني بفاس.. نهاية الأشغال الكبرى متم نونبر"),
            ("ar", "تأخر تأهيل المركب الرياضي لفاس وتوقف أشغال ملعب الحسن الثاني يصلان إلى البرلمان"),
            ("ar", "المغرب الفاسي يستقبل ضيوفه خارج ملعب الحسن الثاني"),
        ]:
            self.assertTrue(fn.other_stadium(t, lang), t)

    def test_pas_fes(self):
        for lang, t in [
            ("fr", "Mondial 2030: Benslimane, Marrakech, Fès… où en sont les six stades marocains?"),
            ("fr", "Grand Stade Hassan II : la toiture prend forme"),
            ("fr", "Les professionnels du stade"),
            ("ar", "ملعب الحسن الثاني ببنسليمان يكشف ملامحه الكبرى"),
            ("ar", "من فاس إلى بنسليمان: أين وصلت ملاعب المونديال؟"),
            ("ar", "أنفاس بريس: ملعب الحسن الثاني سيفتح أبوابه للرجاء والوداد"),
            ("ar", "المنافسة على نهائي المونديال تشتعل"),
        ]:
            self.assertFalse(fn.other_stadium(t, lang), t)


class Lecture(unittest.TestCase):
    def test_champs(self):
        (a,) = fn.parse(rss([(TOITURE[0], "Medias24", ago(6))]), "fr", NOW)
        self.assertEqual(a["title"], TOITURE[0])
        self.assertEqual(a["source"], "Medias24")
        self.assertEqual(a["date"], "2026-12-07T23:00:00Z")
        self.assertRegex(a["id"], r"^[0-9a-f]{7}$")
        self.assertTrue(a["url"].startswith("https://news.example/"))

    def test_plus_recent_d_abord(self):
        got = fn.parse(rss([(PELOUSE[0], "A", ago(9)), (TOITURE[0], "B", ago(1)), (OTIS_1[0], "C", ago(4))]), "fr", NOW)
        self.assertEqual(titles(got), [TOITURE[0], OTIS_1[0], PELOUSE[0]])

    def test_ignore_les_dates_impossibles(self):
        rows = [
            ("Stade : article daté de l'an prochain", "A", NOW + timedelta(days=300)),
            ("Stade : article sans date", "B", ""),
            ("Stade : article à la date illisible", "C", "hier soir"),
            ("Stade : article normal", "D", ago(1)),
            ("Stade : article de tout à l'heure", "E", NOW + timedelta(hours=2)),  # décalage d'horloge toléré
        ]
        self.assertEqual(titles(fn.parse(rss(rows), "fr", NOW)),
                         ["Stade : article de tout à l'heure", "Stade : article normal"])

    def test_meme_lien_une_seule_fois(self):
        row = (TOITURE[0], "Medias24", ago(2))
        self.assertEqual(len(fn.parse(rss([row, row]), "fr", NOW)), 1)

    def test_page_qui_n_est_pas_un_flux(self):
        with self.assertRaises(Exception):
            fn.parse(b"<html><body>Our systems have detected unusual traffic</body>", "fr", NOW)


class Regroupement(unittest.TestCase):
    def test_meme_nouvelle_une_seule_ligne(self):
        got = stories([(*IBC_2, ago(3, 1)), (*IBC_1, ago(3, 5)), (*TOITURE, ago(6))])
        self.assertEqual(titles(got), [IBC_1[0], TOITURE[0]])  # le premier média à avoir publié
        self.assertEqual(got[0]["source"], "Le360 Sport")
        self.assertEqual(names(got[0]), ["RADIOMARS"])
        self.assertNotIn("others", got[1])

    def test_reprise_avec_son_titre_et_son_lien(self):
        radiomars = fn.parse(rss([(*IBC_2, ago(3, 1))]), "fr", NOW)[0]
        got = stories([(*IBC_2, ago(3, 1)), (*IBC_1, ago(3, 5))])
        self.assertEqual(got[0]["others"],
                         [{"source": "RADIOMARS", "title": IBC_2[0], "url": radiomars["url"]}])
        self.assertNotEqual(got[0]["url"], radiomars["url"])

    def test_nouvelles_differentes_restent_separees(self):
        got = stories([(*PELOUSE, ago(2)), (*OTIS_1, ago(2)), (*TOITURE, ago(2)), (*IBC_1, ago(2))])
        self.assertEqual(len(got), 4)
        self.assertTrue(all("others" not in s for s in got))

    def test_trop_eloignees_dans_le_temps(self):
        self.assertEqual(len(stories([(*OTIS_1, ago(8)), (*OTIS_2, ago(6))])), 1)
        self.assertEqual(len(stories([(*OTIS_1, ago(8)), (*OTIS_2, ago(3))])), 2)

    def test_article_republie(self):
        # Même titre, guillemets différents, six jours plus tard : c'est le même article.
        got = stories([(*CAMP_NOU_1, ago(7)), (*CAMP_NOU_2, ago(1))], "ar")
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["source"], names(got[0])), ("Attasiaa", ["Hespress"]))
        self.assertEqual(len(stories([(*CAMP_NOU_1, ago(14)), (*CAMP_NOU_2, ago(1))], "ar")), 2)

    def test_meme_media_pas_compte_deux_fois(self):
        got = stories([(IBC_1[0], "RADIOMARS", ago(3)), (*IBC_2, ago(2))])
        self.assertEqual(len(got), 1)
        self.assertNotIn("others", got[0])

    def test_la_ligne_affichee_ne_change_pas(self):
        # Hier la page montrait l'article de RADIOMARS. Aujourd'hui Google renvoie aussi un
        # article plus ancien : la ligne garde son identifiant, donc pas de faux « nouveau ».
        first = stories([(*IBC_2, ago(3, 1))])
        again = stories([(*IBC_2, ago(3, 1)), (*IBC_1, ago(3, 5))], old=first)
        self.assertEqual(again[0]["id"], first[0]["id"])
        self.assertEqual(names(again[0]), ["Le360 Sport"])

    def test_medias_deja_comptes_restent(self):
        first = stories([(*IBC_1, ago(3, 5)), (*IBC_2, ago(3, 1))])
        again = stories([(*IBC_1, ago(3, 5))], old=first)  # Google ne renvoie plus RADIOMARS
        self.assertEqual(again, first)

    def test_reprises_dans_un_ordre_stable(self):
        # Un troisième média arrive, paru avant RADIOMARS, et RADIOMARS publie un second
        # article : RADIOMARS garde sa place et son premier lien, le nouveau se range après.
        first = stories([(*IBC_1, ago(3, 5)), (*IBC_2, ago(3, 1))])
        rows = [(*IBC_1, ago(3, 5)), (*IBC_2, ago(3, 1)), (IBC_1[0], "Le Matin", ago(3, 3)),
                (IBC_1[0], "RADIOMARS", ago(2))]
        again = stories(rows, old=first)
        self.assertEqual(len(again), 1)
        self.assertEqual(names(again[0]), ["RADIOMARS", "Le Matin"])
        self.assertEqual(again[0]["others"][0], first[0]["others"][0])
        self.assertEqual(stories(rows, old=again), again)

    def test_ancien_format_noms_seuls(self):
        # Avant, « others » ne gardait que les noms. Le média reste compté, et retrouve
        # son titre et son lien dès que Google renvoie son article.
        first = stories([(*IBC_1, ago(3, 5)), (*IBC_2, ago(3, 1))])
        link = first[0]["others"][0]["url"]
        old = [dict(first[0], others=["RADIOMARS"])]
        absent = stories([(*IBC_1, ago(3, 5))], old=old)
        self.assertEqual(absent[0]["others"], [{"source": "RADIOMARS"}])
        back = stories([(*IBC_1, ago(3, 5)), (*IBC_2, ago(3, 1))], old=absent)
        self.assertEqual(back[0]["others"], [{"source": "RADIOMARS", "title": IBC_2[0], "url": link}])

    def test_reprises_abimees(self):
        first = stories([(*IBC_1, ago(3, 5))])[0]
        junk = [None, 3, "", {"source": ""}, {"title": "sans nom"}, ["x"],
                {"source": "Piège", "title": "t", "url": "javascript:alert(1)"},
                {"source": "Sans titre", "url": "https://news.example/x"}]
        got = stories([(*IBC_1, ago(3, 5))], old=[dict(first, others=junk)])
        self.assertEqual(got[0]["others"], [{"source": "Piège"}, {"source": "Sans titre"}])
        for broken in ("RADIOMARS", 5, {"source": "RADIOMARS"}):
            got = stories([(*IBC_1, ago(3, 5))], old=[dict(first, others=broken)])
            self.assertNotIn("others", got[0])

    def test_article_sorti_du_flux_reste_affiche(self):
        first = stories([(*TOITURE, ago(6)), (*PELOUSE, ago(9))])
        again = stories([(*OTIS_1, ago(1))], old=first)
        self.assertEqual(titles(again), [OTIS_1[0], TOITURE[0], PELOUSE[0]])

    def test_ancienne_liste_abimee(self):
        old = [
            {"id": "aaaaaaa", "title": "Stade : entrée sans date", "source": "A", "url": "https://x.example/1"},
            {"id": "bbbbbbb", "title": "Stade : date illisible", "source": "A", "url": "https://x.example/2", "date": "hier"},
            {"id": "ccccccc", "title": "Bourse de Casablanca en hausse", "source": "A", "url": "https://x.example/3",
             "date": "2026-12-01T10:00:00Z"},  # hors sujet : ne revient pas
            {"id": "ddddddd", "title": "Stade : entrée correcte", "source": "A", "url": "https://x.example/4",
             "date": "2026-12-01T10:00:00Z"},
            "n'importe quoi",
        ]
        got = stories([(*TOITURE, ago(6))], old=old)
        self.assertEqual(titles(got), [TOITURE[0], "Stade : entrée correcte"])

    def test_quinze_lignes_au_plus(self):
        rows = [(f"Grand Stade Hassan II : le lot numero{n} attribué à entreprise{n}", f"M{n}", ago(4 * n)) for n in range(20)]
        got = stories(rows)
        self.assertEqual(len(got), fn.MAX_ITEMS)
        self.assertEqual(got[0]["title"], rows[0][0])
        self.assertEqual([s["date"] for s in got], sorted((s["date"] for s in got), reverse=True))

    def test_stade_de_fes_ecarte_avec_ses_reprises(self):
        rows = [
            ("ملعب الحسن الثاني بفاس: انتهاء أشغال البناء الكبرى متم نونبر", "Maroc24", ago(30, 1)),
            ("انتهاء أشغال البناء الكبرى بملعب الحسن الثاني بفاس", "الاتحاد", ago(29)),
            ("انتهاء أشغال البناء الكبرى بملعب الحسن الثاني متم نونبر", "مدار21", ago(30)),  # ne cite pas Fès
            ("ملعب الحسن الثاني ببنسليمان يكشف ملامحه الكبرى", "Le 360", ago(25)),
        ]
        self.assertEqual(titles(stories(rows, "ar")), ["ملعب الحسن الثاني ببنسليمان يكشف ملامحه الكبرى"])


class VraisTitres(unittest.TestCase):
    """Les 100 articles de chaque flux du 13 décembre 2026."""

    @classmethod
    def setUpClass(cls):
        cls.items = {lang: fn.parse(rss(REAL[lang], raw=True), lang, NOW) for lang in ("fr", "ar")}
        cls.groups = {lang: fn.group(cls.items[lang], lang) for lang in ("fr", "ar")}

    def full_list(self, lang):
        saved = fn.MAX_ITEMS
        self.addCleanup(setattr, fn, "MAX_ITEMS", saved)
        fn.MAX_ITEMS = 999
        return fn.build(self.items[lang], [], lang)

    def test_hors_sujet_ecartes(self):
        fr = " | ".join(titles(self.items["fr"]))
        self.assertNotIn("intelligence artificielle", fr)
        self.assertNotIn("MASTERCARD", fr)
        self.assertEqual(len(self.items["fr"]), 98)
        self.assertEqual(len(self.items["ar"]), 100)

    def test_titres_allusifs_gardes(self):
        ar = titles(self.items["ar"])
        self.assertIn("لقجع يكشف موعد اكتمال أضخم مشاريع المغرب الرياضية", ar)
        self.assertIn("الصرح يكشف ملامحه الكبرى", ar)
        self.assertTrue(any("Camp Nou" in t for t in titles(self.items["fr"])))

    def test_titres_sans_nom_de_media(self):
        for lang in ("fr", "ar"):
            for a in self.items[lang]:
                self.assertFalse(a["title"].endswith(a["source"]), a["title"])
                self.assertNotIn(" - Hespress", a["title"])
                self.assertNotIn("Numéro un de l'information", a["title"])
        self.assertIn("Hespress Français", {a["source"] for a in self.items["fr"]})

    def test_doublons_francais(self):
        g = self.groups["fr"]
        self.assertEqual(len(group_with(g, "IBC de Casablanca inqui")), 2)
        self.assertIs(group_with(g, "IBC de Casablanca inqui"), group_with(g, "sous pression"))
        self.assertIs(group_with(g, "Figueras retenu"), group_with(g, "285 millions de dirhams"))
        self.assertEqual(len(group_with(g, "Royalverd poseront la pelouse")), 3)
        self.assertEqual(len(group_with(g, "370 MDH pour aménager")), 3)

    def test_nouvelles_francaises_distinctes(self):
        g = self.groups["fr"]
        self.assertEqual(len(group_with(g, "Grand Stade de Tanger")), 1)
        self.assertIsNot(group_with(g, "277 MDH relancé"), group_with(g, "pelouse attribué"))
        self.assertIsNot(group_with(g, "Grande Mosquée"), group_with(g, "subjugue la délégation"))
        self.assertIsNot(group_with(g, "en images"), group_with(g, "Diapo: images du chantier"))
        self.assertIsNot(group_with(g, "Figueras retenu"), group_with(g, "pelouse attribué"))

    def test_deux_mots_communs_ne_suffisent_pas(self):
        # « Préparation des villes » d'un côté, la délégation de la FIFA de l'autre : même
        # jour, deux mots rares en commun, deux articles différents.
        rows = [r for r in REAL["ar"]] + [
            ["إنبهار وفد الفيفا بملعب الحسن الثاني وجاهزية مدن المغرب للمونديال - زنقة 20", "زنقة 20",
             "Fri, 04 Dec 2026 13:56:00 GMT"]]
        g = fn.group(fn.parse(rss(rows, raw=True), "ar", NOW), "ar")
        self.assertEqual(len(group_with(g, "من جاهزية المدن إلى اختبار العائد")), 1)
        self.assertEqual(len(group_with(g, "إنبهار وفد الفيفا")), 1)
        # Le prix de cette prudence : ce doublon-ci reste sur deux lignes.
        fr = self.groups["fr"]
        self.assertIsNot(group_with(fr, "92,5 MDH pour l’aire de jeu"), group_with(fr, "pelouse attribué"))

    def test_doublons_arabes(self):
        g = self.groups["ar"]
        camp_nou = group_with(g, "جهزت «كامب نو»")
        self.assertEqual(sorted(a["source"] for a in camp_nou), ["Attasiaa", "Hespress"])
        self.assertIs(group_with(g, "الصرح يكشف"), group_with(g, "ببنسليمان يكشف ملامحه"))
        self.assertGreaterEqual(len(group_with(g, "سيكون جاهزا مطلع 2028")), 4)

    def test_une_nouvelle_ne_s_etale_pas(self):
        for lang in ("fr", "ar"):
            for g in self.groups[lang]:
                days = [fn.when(a) for a in g]
                self.assertLessEqual((max(days) - min(days)).days, fn.NEAR_WINDOW, titles(g))

    def test_stade_de_fes_absent(self):
        shown = titles(self.full_list("ar"))
        self.assertGreater(len(shown), 55)
        self.assertFalse([t for t in shown if "فاس" in t])
        # deux reprises qui ne citent pas Fès dans leur titre, écartées avec leur groupe
        self.assertNotIn("موعد انتهاء أشغال ملعب الحسن الثاني", shown)
        self.assertNotIn("انتهاء الأشغال الكبرى بملعب الحسن الثاني نهاية نونبر", shown)
        self.assertIn("الصرح يكشف ملامحه الكبرى", shown)  # Benslimane, sans le dire : gardé
        # des travaux aussi, mais ceux de Benslimane : gardés
        self.assertIn("أشغال ملعب الحسن الثاني الكبير ببنسليمان تتقدم مع وصول أولى دعامات السقف", shown)
        self.assertIn("لقجع: \"أشغال ملعب الحسن الثاني ستنتهي مطلع 2028\"", shown)

    def test_liste_affichee(self):
        for lang in ("fr", "ar"):
            got = fn.build(self.items[lang], [], lang)
            self.assertEqual(len(got), 15)
            self.assertEqual(len({s["id"] for s in got}), 15)
            self.assertEqual([s["date"] for s in got], sorted((s["date"] for s in got), reverse=True))
            for s in got:
                self.assertEqual(set(s) - {"others"}, {"id", "title", "source", "url", "date"})
                self.assertNotIn(s["source"], names(s))
                self.assertEqual(len(names(s)), len(set(names(s))))
                for o in s.get("others", []):
                    self.assertEqual(set(o), {"source", "title", "url"})
                    self.assertTrue(o["url"].startswith("https://"))
                    self.assertNotEqual(o["url"], s["url"])


class Programme(unittest.TestCase):
    """Le script entier, comme le lancera GitHub Actions."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.out = self.path("news.json")
        self.fr = self.write("fr.xml", rss(REAL["fr"], raw=True))
        self.ar = self.write("ar.xml", rss(REAL["ar"], raw=True))

    def path(self, name):
        return os.path.join(self.dir.name, name)

    def write(self, name, data):
        with open(self.path(name), "wb") as f:
            f.write(data)
        return self.path(name)

    def run_script(self, fr=None, ar=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            fn.main(["-o", self.out, "--fr", fr or self.fr, "--ar", ar or self.ar])
        return out.getvalue() + err.getvalue()

    def read(self):
        with open(self.out, encoding="utf-8") as f:
            return json.load(f)

    def test_premier_passage(self):
        self.assertIn("15 nouvelles FR, 15 nouvelles AR", self.run_script())
        data = self.read()
        self.assertEqual((len(data["fr"]), len(data["ar"])), (15, 15))
        self.assertRegex(data["updated"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(data["fr"][0]["title"],
                         "Mondial 2030 : à Casablanca, les stades Tessema et Larbi Zaouli changent de dimension")

    def test_rien_de_neuf_fichier_intact(self):
        self.run_script()
        with open(self.out, "rb") as f:
            before = f.read()
        self.assertIn("Already up to date.", self.run_script())
        with open(self.out, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_google_retire_un_article(self):
        self.run_script()
        first = self.read()["fr"]
        fewer = self.write("fr2.xml", rss(REAL["fr"][1:], raw=True))  # le plus récent a disparu du flux
        self.run_script(fr=fewer)
        self.assertEqual(self.read()["fr"], first)

    def test_un_nouvel_article_arrive(self):
        self.run_script()
        new = ("Grand Stade Hassan II : la première travée de la toiture est posée - Medias24", "Medias24",
               "Sun, 13 Dec 2026 20:00:00 GMT")
        self.run_script(fr=self.write("fr2.xml", rss([new] + REAL["fr"], raw=True)))
        fr = self.read()["fr"]
        self.assertEqual(fr[0]["title"], "Grand Stade Hassan II : la première travée de la toiture est posée")
        self.assertEqual(len(fr), 15)

    def test_flux_en_panne_liste_conservee(self):
        self.run_script()
        before = self.read()
        broken = [
            self.path("absent.xml"),
            self.write("captcha.html", b"<html><body>unusual traffic</body></html>"),
            self.write("coupe.xml", rss(REAL["ar"], raw=True)[:5000]),
            self.write("vide.xml", rss([])),
            self.write("rien.xml", b""),
        ]
        for bad in broken:
            self.run_script(ar=bad)
            self.assertEqual(self.read(), before, bad)
        self.assertIn("flux indisponible", self.run_script(ar=broken[0]))
        self.assertEqual(self.read(), before)

    def test_deux_flux_en_panne_code_d_erreur(self):
        # La mise à jour automatique s'appuie sur ce code d'erreur pour réessayer puis signaler la panne.
        self.run_script()
        before = self.read()
        vide = self.write("vide.xml", rss([]))
        for fr, ar in ((self.path("absent.xml"), self.path("absent.xml")), (vide, vide), (self.path("absent.xml"), vide)):
            with self.assertRaises(SystemExit) as stop:
                self.run_script(fr=fr, ar=ar)
            self.assertIn("deux flux", str(stop.exception.code))
            self.assertEqual(self.read(), before)

    def test_une_langue_en_panne_l_autre_avance(self):
        self.run_script()
        before = self.read()
        new = ("Grand Stade Hassan II : la pelouse est semée - Medias24", "Medias24", "Sun, 13 Dec 2026 20:00:00 GMT")
        self.run_script(fr=self.write("fr2.xml", rss([new] + REAL["fr"], raw=True)), ar=self.path("absent.xml"))
        after = self.read()
        self.assertEqual(after["ar"], before["ar"])
        self.assertEqual(after["fr"][0]["title"], "Grand Stade Hassan II : la pelouse est semée")

    def test_aucun_article_nulle_part(self):
        with self.assertRaises(SystemExit):
            self.run_script(fr=self.path("absent.xml"), ar=self.path("absent.xml"))
        self.assertFalse(os.path.exists(self.out))

    def test_news_json_illisible(self):
        for junk in (b"{ pas du json", b"[]", b'{"fr": "x", "ar": null}'):
            self.write("news.json", junk)
            self.run_script()
            self.assertEqual(len(self.read()["fr"]), 15)

    def test_ancien_format_sans_regroupement(self):
        # La liste d'avant ce changement : un article par ligne, doublons compris.
        old = {"updated": "2026-12-12T00:30:29Z", "ar": []}
        old["fr"] = [dict(a) for a in fn.parse(rss(REAL["fr"], raw=True), "fr", NOW)[:15]]
        self.write("news.json", json.dumps(old, ensure_ascii=False).encode("utf-8"))
        self.run_script()
        fr = self.read()["fr"]
        ibc = [s for s in fr if "IBC de Casablanca" in s["title"]]
        self.assertEqual(len(ibc), 1)
        self.assertEqual(len(ibc[0]["others"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
