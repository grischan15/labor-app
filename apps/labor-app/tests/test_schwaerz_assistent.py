"""Redaction wizard backend: layout (Einteilung) <-> SchwaerzVorlage, on synthetic pages built in the test."""
import pytest

from labor_app.pipeline.assistent import EinteilungUngueltig
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.schwaerz_assistent import (_uebersetzen_schwaerz, einteilung_aus_vorlage, einteilung_hash,
                                                   einteilung_vorschlag, vorschau_flaechen,
                                                   tabellen_einteilung_ergaenzen, vorlage_aus_einteilung)
from labor_app.pipeline.vorlage import Feld, Kopfzone, Vorlage

VERBOTEN = ["Greta", "Fiktivhain", "14.03.1979", "14.03.79", "1979-03-14"]


def box(seite, x0, y0, x1, y1, text):
    return Box(seite, x0, y0, x1, y1, text)


def seiten_bauen() -> list[Seite]:
    s0 = Seite(0, [
        box(0, 0.05, 0.02, 0.50, 0.05, "Testlabor Ampelhausen"),
        box(0, 0.05, 0.08, 0.18, 0.10, "Patient(in):"),
        box(0, 0.20, 0.08, 0.40, 0.10, "Greta Fiktivhain"),
        box(0, 0.05, 0.12, 0.20, 0.14, "Geburtsdatum:"),
        box(0, 0.22, 0.12, 0.34, 0.14, "14.03.1979"),
        box(0, 0.05, 0.16, 0.20, 0.18, "Probennahme:"),
        box(0, 0.22, 0.16, 0.34, 0.18, "03.05.2026"),
        box(0, 0.05, 0.30, 0.30, 0.32, "Natrium 140 mmol/l"),
    ], "seite_1.png", "text")
    s1 = Seite(1, [
        box(1, 0.05, 0.02, 0.18, 0.04, "Patient(in):"),
        box(1, 0.20, 0.02, 0.40, 0.04, "Greta Fiktivhain"),
        box(1, 0.05, 0.30, 0.30, 0.32, "Kalium 4.1 mmol/l"),
    ], "seite_2.png", "text")
    return [s0, s1]


def einteilung(**aenderungen) -> dict:
    e = {
        "kopf": {"erste": 0.19, "folge": 0.06, "folge_ohne_kopf": []},
        "fuss": 0.92,
        "kaesten": [{"seite": 0, "x0": 0.20, "y0": 0.08, "x1": 0.45, "y1": 0.10, "seiten": "erste"}],
        "freigaben": [],
        "felder": {"probendatum": {"seite": 0, "x": 0.28, "y": 0.17}, "geburtsdatum": {"seite": 0, "x": 0.28, "y": 0.13},
                   "befunddatum": None, "name": {"seite": 0, "x": 0.30, "y": 0.09}},
        "labor": "Testlabor Ampelhausen",
        "name": "Testlabor Ampelhausen Standard",
        "erkennungsmerkmal": ["Testlabor Ampelhausen"],
    }
    e.update(aenderungen)
    return e


def rund(k):
    return {n: round(k[n], 4) if isinstance(k[n], float) else k[n] for n in k}


def test_roundtrip():
    seiten = seiten_bauen()
    e = einteilung()
    v, _ = vorlage_aus_einteilung(seiten, e, VERBOTEN)
    zurueck = einteilung_aus_vorlage(v, seiten, VERBOTEN)
    assert [rund(k) for k in zurueck["kaesten"]] == [rund(k) for k in e["kaesten"]]
    assert zurueck["kopf"] == e["kopf"]
    assert zurueck["fuss"] == e["fuss"]
    assert zurueck["kopf_seiten"] == [0.19, 0.06] and zurueck["fuss_seiten"] == [0.92, 0.92]
    assert v.kopfzonen == [] and {r.art for r in v.raender} == {"kopf", "fuss"}  # written in the new format only
    for rolle in ("probendatum", "geburtsdatum"):
        assert zurueck["felder"][rolle] == e["felder"][rolle]
    assert zurueck["erkennungsmerkmal"] == e["erkennungsmerkmal"]
    assert not any(f.rolle == "name" for f in v.felder)  # the name is only used for the warning


def test_kasten_anker_nie_patientendaten():
    seiten = seiten_bauen()
    neben_name = {"seite": 0, "x0": 0.45, "y0": 0.08, "x1": 0.70, "y1": 0.10, "seiten": "erste"}
    v, hinweise = vorlage_aus_einteilung(seiten, einteilung(kaesten=[neben_name]), VERBOTEN)
    assert v.kaesten[0].anker == ""
    assert any(h["schritt"] == 2 and "haengt an keiner Beschriftung" in h["text"] for h in hinweise)

    neben_label = {"seite": 0, "x0": 0.20, "y0": 0.08, "x1": 0.45, "y1": 0.10, "seiten": "erste"}
    v, hinweise = vorlage_aus_einteilung(seiten, einteilung(kaesten=[neben_label]), VERBOTEN)
    # Laid over the name: the nearest box on its left is the label, so it follows the label.
    assert v.kaesten[0].anker in ("Patient(in)", "Patient(in):")
    nur_label = dict(neben_label, y0=0.12, y1=0.14, x0=0.40, x1=0.60)
    seiten[0].boxes.remove(seiten[0].boxes[4])  # no birth date box beside "Geburtsdatum:" any more
    v, _ = vorlage_aus_einteilung(seiten, einteilung(kaesten=[nur_label], felder={
        "probendatum": {"seite": 0, "x": 0.28, "y": 0.17}}), VERBOTEN)
    assert v.kaesten[0].anker in ("Geburtsdatum", "Geburtsdatum:")


def test_kasten_haengt_an_beschriftung():
    seiten = seiten_bauen()
    unter_label = {"seite": 0, "x0": 0.05, "y0": 0.105, "x1": 0.30, "y1": 0.115, "seiten": "erste"}
    v, hinweise = vorlage_aus_einteilung(seiten, einteilung(kaesten=[unter_label]), VERBOTEN)
    assert v.kaesten[0].anker in ("Patient(in)", "Patient(in):")
    assert (v.kaesten[0].anker_x, v.kaesten[0].anker_y) == (0.05, 0.08)
    assert not any("haengt an keiner" in h["text"] for h in hinweise)


def test_warnung_geburtsdatum_sichtbar():
    seiten = seiten_bauen()
    e = einteilung(kopf={"erste": None, "folge": 0.06, "folge_ohne_kopf": []})
    v, hinweise = vorlage_aus_einteilung(seiten, e, VERBOTEN)
    assert any(h["schritt"] == 3 and "sichtbar" in h["text"] and "Geburtsdatum" in h["text"] for h in hinweise)
    # With the header line below the birth date there is no such warning.
    _, ohne = vorlage_aus_einteilung(seiten, einteilung(), VERBOTEN)
    assert not any(h["schritt"] == 3 for h in ohne)


def test_probendatum_pflicht():
    felder = {"probendatum": None, "geburtsdatum": {"seite": 0, "x": 0.28, "y": 0.13}, "befunddatum": None,
              "name": None}
    with pytest.raises(EinteilungUngueltig) as fehler:
        vorlage_aus_einteilung(seiten_bauen(), einteilung(felder=felder), VERBOTEN)
    # the dates are tapped in step 3 of this wizard (step 4 is "Benennen")
    assert any(f["schritt"] == 3 for f in fehler.value.fehler)
    assert not any(f["schritt"] == 4 for f in fehler.value.fehler)


def test_erkennungsmerkmal_nie_patientendaten():
    with pytest.raises(EinteilungUngueltig) as fehler:
        vorlage_aus_einteilung(seiten_bauen(), einteilung(erkennungsmerkmal=["Greta Fiktivhain"]), VERBOTEN)
    assert any(f["schritt"] == 4 and f.get("feld") == "erkennungsmerkmal" for f in fehler.value.fehler)


def test_vorschlag_aus_tabellen_vorlage():
    seiten = seiten_bauen()
    tv = Vorlage("Testlabor Standard", "Testlabor Ampelhausen", ["Testlabor Ampelhausen"], [],
                 kopfzonen=[Kopfzone("Probennahme", 0.16, 0.19, "erste"), Kopfzone("Patient(in)", 0.02, 0.06, "folge")],
                 seitenfuss_ab=0.92, felder=[Feld("probendatum", "Probennahme"), Feld("geburtsdatum", "Geburtsdatum")])
    e = einteilung_vorschlag(seiten, VERBOTEN, tv)
    assert e["kopf"] == {"erste": 0.19, "folge": 0.06, "folge_ohne_kopf": []}
    assert e["fuss"] == 0.92
    assert e["felder"]["probendatum"] == {"seite": 0, "x": 0.28, "y": 0.17}
    assert e["felder"]["geburtsdatum"] == {"seite": 0, "x": 0.28, "y": 0.13}
    assert e["erkennungsmerkmal"] == ["Testlabor Ampelhausen"]
    assert e["kaesten"] == [] and e["freigaben"] == []
    # without a table template the suggestion comes from the report itself
    ohne = einteilung_vorschlag(seiten, VERBOTEN, None)
    assert ohne["kaesten"] == [] and "kopf" in ohne and "felder" in ohne


def test_hash_stabil():
    a = einteilung()
    b = {k: a[k] for k in reversed(list(a))}
    assert list(a) != list(b)
    assert einteilung_hash(a) == einteilung_hash(b)
    assert einteilung_hash(a) != einteilung_hash(einteilung(fuss=0.9))


def test_tabellen_einteilung_ergaenzen():
    seiten = seiten_bauen()
    v, _ = vorlage_aus_einteilung(seiten, einteilung(), VERBOTEN)
    vorschlag_ohne_felder = {
        "streifen": [{"seite": 0, "y_von": 0.0, "y_bis": 1.0, "etikett": "tabellen", "neu": False}],
        "kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0, "tabellen": [],
        "felder": {"probendatum": None, "geburtsdatum": None, "befunddatum": None},
        "labor": "", "name": "", "erkennungsmerkmal": [], "fussnoten": False,
    }
    neu = tabellen_einteilung_ergaenzen(vorschlag_ohne_felder, v, seiten, VERBOTEN)
    assert neu["felder"]["probendatum"] == {"seite": 0, "x": 0.28, "y": 0.17}
    assert neu["streifen"] == vorschlag_ohne_felder["streifen"]
    assert neu["tabellen"] == [] and neu["fussnoten"] is False
    assert neu["kopf"]["erste"] == 0.19 and neu["fuss"] == 0.92
    assert neu["erkennungsmerkmal"] == ["Testlabor Ampelhausen"] and neu["labor"] == "Testlabor Ampelhausen"
    assert vorschlag_ohne_felder["felder"]["probendatum"] is None  # input untouched


class _Maske:
    def __init__(self, schwarz=(), frei=(), kaesten=()):
        self.schwarz, self.frei, self.kaesten = list(schwarz), list(frei), list(kaesten)


FELD = (0.22, 0.12, 0.34, 0.14)


def test_unter_schwarz_teilweise_verdeckt():
    from labor_app.pipeline.schwaerz_assistent import _unter_schwarz
    # header line at 0.137 leaves the lower edge of the field readable (all old sample points were covered)
    assert not _unter_schwarz(FELD, _Maske(schwarz=[(0.0, 0.0, 1.0, 0.137)]))
    assert _unter_schwarz(FELD, _Maske(schwarz=[(0.0, 0.0, 1.0, 0.14)]))


def test_unter_schwarz_kleine_freigabe():
    from labor_app.pipeline.schwaerz_assistent import _unter_schwarz
    schwarz = [(0.0, 0.0, 1.0, 0.2)]
    assert not _unter_schwarz(FELD, _Maske(schwarz=schwarz, frei=[(0.29, 0.125, 0.295, 0.128)]))
    assert _unter_schwarz(FELD, _Maske(schwarz=schwarz, frei=[(0.5, 0.1, 0.6, 0.15)]))


def test_unter_schwarz_mehrere_kaesten():
    from labor_app.pipeline.schwaerz_assistent import _unter_schwarz
    teile = [(0.2, 0.11, 0.28, 0.15), (0.28, 0.11, 0.35, 0.15)]
    assert _unter_schwarz(FELD, _Maske(kaesten=teile))
    assert not _unter_schwarz(FELD, _Maske(kaesten=[teile[0], (0.2801, 0.11, 0.35, 0.15)]))


@pytest.mark.parametrize("feld,leer,wort", [("erkennungsmerkmal", [], "Erkennungsmerkmal"),
                                            ("labor", "", "Labor"), ("name", "", "Name der Vorlage")])
def test_fehlende_angaben_zeigen_auf_den_letzten_schritt(feld, leer, wort):
    with pytest.raises(EinteilungUngueltig) as e:
        vorlage_aus_einteilung(seiten_bauen(), einteilung(**{feld: leer}), VERBOTEN)
    assert any(f["schritt"] == 4 and wort in f["text"] for f in e.value.fehler), e.value.fehler
    assert not any("Einteilung der Seiten passt so nicht" in f["text"] for f in e.value.fehler)


# ---------------------------------------------------------------- labels of boxes, page kinds, no physician switch

def _mit_validierung() -> list[Seite]:
    """Like `seiten_bauen`, plus a fixed label that only stands on page 1 (e.g. a validation line)."""
    seiten = seiten_bauen()
    seiten[0].boxes.append(box(0, 0.05, 0.50, 0.30, 0.52, "Befund validiert durch"))
    return seiten


VALIDIERT = {"seite": 0, "x0": 0.32, "y0": 0.50, "x1": 0.60, "y1": 0.52, "seiten": "alle"}


def test_beschriftung_eines_kastens():
    from labor_app.pipeline.schwaerz_assistent import beschriftung
    seiten = _mit_validierung()
    assert beschriftung(seiten, VALIDIERT, VERBOTEN) == "Befund validiert durch"
    ueber_name = {"seite": 0, "x0": 0.20, "y0": 0.08, "x1": 0.45, "y1": 0.10}
    assert beschriftung(seiten, ueber_name, VERBOTEN) in ("Patient(in)", "Patient(in):")
    # nearest text is the customer's name: no label, and never the name
    neben_name = {"seite": 0, "x0": 0.45, "y0": 0.08, "x1": 0.70, "y1": 0.10}
    assert beschriftung(seiten, neben_name, VERBOTEN) is None
    assert beschriftung(seiten, {"seite": 1, "x0": 0.5, "y0": 0.6, "x1": 0.7, "y1": 0.7}, VERBOTEN) is None
    assert beschriftung(seiten, {"seite": 5, "x0": 0.1, "y0": 0.1, "x1": 0.2, "y1": 0.2}, VERBOTEN) is None
    assert beschriftung(seiten, {"x0": 0.1}, VERBOTEN) is None


def test_einteilung_ohne_arzt_mit_beschriftungen():
    seiten = _mit_validierung()
    v, _ = vorlage_aus_einteilung(seiten, einteilung(kaesten=[*einteilung()["kaesten"], VALIDIERT]), VERBOTEN)
    e = einteilung_aus_vorlage(v, seiten, VERBOTEN)
    assert "arzt_schwaerzen" not in e and "kaesten_beschriftet" not in e
    assert all("arzt" not in k for k in [*e["kaesten"], *e["freigaben"]])
    assert e["kaesten_beschriftung"][0] in ("Patient(in)", "Patient(in):")
    assert e["kaesten_beschriftung"][1] == "Befund validiert durch"
    ohne = einteilung(kaesten=[{"seite": 1, "x0": 0.5, "y0": 0.6, "x1": 0.7, "y1": 0.7, "seiten": "folge"}])
    v, _ = vorlage_aus_einteilung(seiten, ohne, VERBOTEN)
    assert einteilung_aus_vorlage(v, seiten, VERBOTEN)["kaesten_beschriftung"] == [None]
    assert "arzt_schwaerzen" not in einteilung_vorschlag(seiten, VERBOTEN, None)


def test_alte_einteilung_mit_arzt_wird_ignoriert():
    seiten = seiten_bauen()
    alt = einteilung(arzt_schwaerzen=True, kaesten=[{**einteilung()["kaesten"][0], "arzt": True}])
    v, _ = vorlage_aus_einteilung(seiten, alt, VERBOTEN)
    assert v.validieren() == [] and len(v.kaesten) == 1
    assert "arzt" not in v.to_dict()["kaesten"][0] and "arzt_schwaerzen" not in v.to_dict()


def test_kasten_letzte_seite():
    seiten = _mit_validierung()
    v, _ = vorlage_aus_einteilung(seiten, einteilung(kaesten=[{**VALIDIERT, "seiten": "letzte"}]), VERBOTEN)
    assert v.kaesten[0].seiten == "letzte" and v.validieren() == []
    with pytest.raises(EinteilungUngueltig):
        vorlage_aus_einteilung(seiten, einteilung(kaesten=[{**VALIDIERT, "seiten": "vorletzte"}]), VERBOTEN)


def test_fehlende_beschriftung_nennt_kasten():
    """The label stands only on page 1, the box applies to every page: the hint about page 2 names the box, so the
    wizard can offer 'only where the label is'. With that tick there is no box and no hint on page 2."""
    seiten = _mit_validierung()
    v, hinweise = vorlage_aus_einteilung(seiten, einteilung(kaesten=[*einteilung()["kaesten"], VALIDIERT]), VERBOTEN)
    mit_index = [h for h in hinweise if "kasten" in h]
    assert [h["kasten"] for h in mit_index] == [1] and mit_index[0]["schritt"] == 2
    assert mit_index[0]["text"].startswith("Seite 2")
    optional = {**VALIDIERT, "optional": True}
    v, hinweise = vorlage_aus_einteilung(seiten, einteilung(kaesten=[*einteilung()["kaesten"], optional]), VERBOTEN)
    assert v.kaesten[1].optional is True and v.kaesten[1].anker == "Befund validiert durch"
    assert not any("kasten" in h for h in hinweise)


def test_kasten_ueber_der_ganzen_zeile_haengt_an_ihrem_anfang():
    # The box covers its own label line ("Befund validiert durch <Name> am <Datum>"): the label is the line start,
    # never the rest of the line (name, date).
    from labor_app.pipeline.schwaerz_assistent import beschriftung
    zeile = Box(0, 0.10, 0.50, 0.65, 0.512, "Befund validiert durch Frau Fiktiva Beispiel am 01.02.26 um 10:00 Uhr.")
    seiten = [Seite(0, [zeile], "", "text")]
    kasten = {"seite": 0, "x0": 0.09, "y0": 0.495, "x1": 0.99, "y1": 0.518}
    assert beschriftung(seiten, kasten, VERBOTEN) == "Befund validiert durch"
    # a line that is the customer's name is never a label
    name = Box(0, 0.10, 0.30, 0.40, 0.312, " ".join(VERBOTEN[:2]))
    assert beschriftung([Seite(0, [name], "", "text")],
                        {"seite": 0, "x0": 0.09, "y0": 0.295, "x1": 0.5, "y1": 0.318}, VERBOTEN) is None


# ---------------------------------------------------------------- step 4 "Benennen" (spec 2026-11-20, goal 4)

def _angaben(**werte) -> dict:
    return {"labor": "Testlabor Ampelhausen", "name": "Testlabor Ampelhausen (PDF)",
            "erkennungsmerkmal": ["Testlabor Ampelhausen"], **werte}


def _felder_von(fehler: list[dict]) -> list[str]:
    return [f["feld"] for f in fehler]


def test_angaben_pruefen_alles_gut(pfade):
    from labor_app.pipeline.schwaerz_assistent import angaben_pruefen
    assert angaben_pruefen(pfade, _angaben(), None, VERBOTEN) == []


@pytest.mark.parametrize("feld,leer", [("labor", ""), ("name", "   "), ("erkennungsmerkmal", []),
                                       ("erkennungsmerkmal", ["  "])])
def test_angaben_pruefen_leer(pfade, feld, leer):
    from labor_app.pipeline.schwaerz_assistent import angaben_pruefen
    fehler = angaben_pruefen(pfade, _angaben(**{feld: leer}), None, VERBOTEN)
    assert _felder_von(fehler) == [feld] and fehler[0]["text"]
    assert set(fehler[0]) == {"feld", "text"}


def test_angaben_pruefen_merkmal_zu_kurz(pfade):
    from labor_app.pipeline.schwaerz_assistent import angaben_pruefen
    from labor_app.pipeline.vorlage import MIN_SIGNATUR_ZEICHEN
    kurz = "T" * (MIN_SIGNATUR_ZEICHEN - 1)
    fehler = angaben_pruefen(pfade, _angaben(erkennungsmerkmal=["Testlabor Ampelhausen", kurz]), None, VERBOTEN)
    assert _felder_von(fehler) == ["erkennungsmerkmal"] and "zu kurz" in fehler[0]["text"]
    lang = "T" * MIN_SIGNATUR_ZEICHEN
    assert angaben_pruefen(pfade, _angaben(erkennungsmerkmal=[lang]), None, VERBOTEN) == []
    # the wizard may send the typed text as it is ("a | b")
    assert _felder_von(angaben_pruefen(pfade, _angaben(erkennungsmerkmal=f"Testlabor | {kurz}"), None, VERBOTEN)) == [
        "erkennungsmerkmal"]


@pytest.mark.parametrize("feld,wert", [("labor", "Labor Fiktivhain"), ("name", "Greta Vorlage"),
                                       ("erkennungsmerkmal", ["Greta Fiktivhain"]),
                                       ("erkennungsmerkmal", ["14.03.1979"])])
def test_angaben_pruefen_persoenliche_daten(pfade, feld, wert):
    from labor_app.pipeline.schwaerz_assistent import angaben_pruefen
    fehler = angaben_pruefen(pfade, _angaben(**{feld: wert}), None, VERBOTEN)
    assert _felder_von(fehler) == [feld]
    assert "persönliche Daten" in fehler[0]["text"]
    # the message never repeats the patient value
    assert not any(v in fehler[0]["text"] for v in VERBOTEN)


def test_angaben_pruefen_name_fuer_anderes_labor_vergeben(pfade):
    from labor_app.pipeline.schwaerz_assistent import angaben_pruefen
    from labor_app.pipeline.schwaerzung import SchwaerzVorlage, speichern
    andere = SchwaerzVorlage("Omega (PDF)", "Omega Diagnostik", ["Omega Diagnostik"],
                             [Feld("probendatum", "Probennahme")])
    speichern(andere, pfade.schwaerz_vorlagen)
    fehler = angaben_pruefen(pfade, _angaben(name="Omega (PDF)"), None, VERBOTEN)
    assert _felder_von(fehler) == ["name"] and "Omega Diagnostik" in fehler[0]["text"]
    # same file name in other spelling counts as well
    assert _felder_von(angaben_pruefen(pfade, _angaben(name="omega (pdf)"), None, VERBOTEN)) == ["name"]
    # the same lab: no message here (saving asks "ersetzen oder anderer Name")
    assert angaben_pruefen(pfade, _angaben(labor="Omega Diagnostik", name="Omega (PDF)"), None, VERBOTEN) == []
    # the template being changed does not count
    assert angaben_pruefen(pfade, _angaben(name="Omega (PDF)"), "Omega (PDF)", VERBOTEN) == []


def test_uebersetzung_namen_auf_schritt_4_mit_feld():
    from labor_app.pipeline.schwaerz_assistent import UEBERSETZUNG, _uebersetzen_schwaerz
    assert {s for m, s, _t in UEBERSETZUNG if m.startswith(("Die Vorlage", "Es fehlt", "Ein Erkennungs"))} == {4}
    aus = _uebersetzen_schwaerz([
        "Die Vorlage hat noch keinen Namen. Trage im Feld 'Name' einen Namen ein.",
        "Es fehlt der Laborname. Trage im Feld 'Labor' ein, von wem der Bericht kommt.",
        "Es fehlt noch ein Erkennungsmerkmal. Waehle im Bericht mindestens einen Text.",
        "Es fehlt das Probendatum. Tippe im Bericht auf das Datum der Probenentnahme.",
    ])
    assert [(h["schritt"], h.get("feld")) for h in aus] == [(4, "name"), (4, "labor"), (4, "erkennungsmerkmal"),
                                                           (3, None)]
    assert not any("unten" in h["text"] for h in aus)  # the fields stand in step 4 itself, not "below"


def _scan_ohne_beschriftung_ueber_der_linie() -> list[Seite]:
    """Like a scanned report: above the header line only name, birth date and address (no "Label:"), the report
    title right below the line."""
    s0 = Seite(0, [
        box(0, 0.60, 0.05, 0.80, 0.07, "Fiktivhain, Greta"),
        box(0, 0.60, 0.08, 0.80, 0.10, "geb. 14.03.1979 w"),
        box(0, 0.10, 0.20, 0.30, 0.22, "Greta Fiktivhain"),
        box(0, 0.10, 0.31, 0.50, 0.33, "Befundbericht"),
        box(0, 0.10, 0.40, 0.30, 0.42, "Natrium 140 mmol/l"),
    ], "seite_1.png", "ocr")
    s1 = Seite(1, [box(1, 0.10, 0.40, 0.30, 0.42, "Kalium 4.1 mmol/l")], "seite_2.png", "ocr")
    return [s0, s1]


def test_kopflinie_mit_beschriftung_unter_der_linie_bleibt_schwarz():
    seiten = _scan_ohne_beschriftung_ueber_der_linie()
    e = {"kopf": {"erste": 0.28, "folge": None, "folge_ohne_kopf": [1]}, "fuss": 1, "kaesten": [], "freigaben": []}
    flaechen = vorschau_flaechen(seiten, e, VERBOTEN)  # used to raise "Zieh die Linie unter den Namen ..."
    assert [f["bbox"] for f in flaechen[0] if f["art"] == "kopf"] == [[0, 0, 1, 0.28]]
    assert not [f for f in flaechen[1] if f["art"] == "kopf"]


def test_kopf_meldung_zeigt_auf_die_linien_und_nicht_auf_den_namen():
    for fehler in ("Seitenkopf 'X': Die Kopflinie muss unter der Beschriftung und auf der Seite liegen. Zieh die "
                   "Linie neu.",
                   "Ein Seitenkopf hat keine Beschriftung, an der die App ihn erkennt. Lerne den Kopf neu an."):
        (h,) = _uebersetzen_schwaerz([fehler])
        assert h["schritt"] == 1, h
        assert "Namen der Person" not in h["text"]
