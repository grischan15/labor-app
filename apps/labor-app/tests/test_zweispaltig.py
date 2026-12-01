from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.tabelle import extrahieren
from labor_app.pipeline.vorlage import Bereich, Feld, Vorlage

H = 0.012


def bx(text, x0, y, seite=0, w=0.35):
    return Box(seite, x0, y - H / 2, x0 + w, y + H / 2, text, 1.0, "text")


def vorlage(trenner):
    text = Bereich("text", "Beurteilung", "Beurteilung", ["Ende"], spalten_trenner=trenner)
    return Vorlage("T", "Labor T", ["Labor T"], [text], [Feld("probendatum", "Entnahme")],
                   seitenkopf_bis=0.0, seitenfuss_ab=1.0)


def texte(boxen_je_seite, trenner):
    seiten = [Seite(i, b, f"seite_{i + 1}.png", "ocr") for i, b in enumerate(boxen_je_seite)]
    ex = extrahieren(vorlage(trenner), seiten)
    return [z.zellen["text"].text for z in ex.zeilen]


def zwei_spalten(seite=0, y0=0.2):
    # rows interleave in y: a plain y sort would read L1 R1 L2 R2 L3 R3
    boxen = []
    for i in range(3):
        boxen.append(bx(f"L{i + 1}", 0.06, y0 + i * 0.02, seite))
        boxen.append(bx(f"R{i + 1}", 0.55, y0 + i * 0.02, seite))
    return boxen


def test_zwei_spalten_lesen_links_dann_rechts():
    boxen = [bx("Beurteilung:", 0.06, 0.1)] + zwei_spalten() + [bx("Ende", 0.06, 0.5)]
    assert texte([boxen], 0.5) == ["L1", "L2", "L3", "R1", "R2", "R3"]


def test_ohne_trenner_unveraendert():
    boxen = [bx("Beurteilung:", 0.06, 0.1)] + zwei_spalten() + [bx("Ende", 0.06, 0.5)]
    assert texte([boxen], None) == ["L1 R1", "L2 R2", "L3 R3"]


def test_ueberschrift_ueber_beide_spalten_zuerst_und_einmal():
    boxen = ([bx("Beurteilung:", 0.06, 0.1), bx("Gesamtbild Labor", 0.06, 0.15, w=0.88)]
             + zwei_spalten(y0=0.2) + [bx("Ende", 0.06, 0.5)])
    assert texte([boxen], 0.5) == ["Gesamtbild Labor", "L1", "L2", "L3", "R1", "R2", "R3"]


def test_volle_breite_mitten_im_text_trennt_die_abschnitte():
    boxen = ([bx("Beurteilung:", 0.06, 0.1)] + zwei_spalten(y0=0.2) + [bx("Zwischentitel", 0.06, 0.3, w=0.88)]
             + [bx("L4", 0.06, 0.34), bx("R4", 0.55, 0.34), bx("Ende", 0.06, 0.5)])
    assert texte([boxen], 0.5) == ["L1", "L2", "L3", "R1", "R2", "R3", "Zwischentitel", "L4", "R4"]


def test_zwei_seiten_je_seite_links_dann_rechts():
    s0 = [bx("Beurteilung:", 0.06, 0.1)] + zwei_spalten(0)
    s1 = [Box(1, b.x0, b.y0, b.x1, b.y1, b.text.replace("L", "M").replace("R", "S")) for b in zwei_spalten(1)] \
        + [bx("Ende", 0.06, 0.5, 1)]
    assert texte([s0, s1], 0.5) == ["L1", "L2", "L3", "R1", "R2", "R3", "M1", "M2", "M3", "S1", "S2", "S3"]


def test_t07_geteilte_ueberschrift_ueber_dem_trenner_gilt_als_volle_breite():
    boxen = ([bx("Beurteilung:", 0.06, 0.1), bx("Gesamtbild", 0.06, 0.15, w=0.44), bx("Labor", 0.51, 0.15, w=0.3)]
             + zwei_spalten(y0=0.2) + [bx("Ende", 0.06, 0.5)])
    assert texte([boxen], 0.5) == ["Gesamtbild Labor", "L1", "L2", "L3", "R1", "R2", "R3"]
