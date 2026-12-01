"""Leak search, one implementation for the release gate of the PDF path and for the leak tests.

Both read a file the same way (`inhalt`) and match the same way (`treffer`), so the release can never search less
thoroughly than the tests do. The gate only knows the customer record (`kunden_werte`); the tests additionally pass
the other personal data of their synthetic reports (address, doctor, sample number)."""
from __future__ import annotations

import re
from pathlib import Path

import pypdfium2 as pdfium

from labor_app import db
from labor_app.pipeline.pruefung import echtwerte_im_text


_STREAM = re.compile(rb"(?<!end)stream(?:\r\n|\n|\r)")
_OBJ = re.compile(rb"\d+\s+\d+\s+obj\b")
_BILD = re.compile(rb"/Subtype\s*/Image(?![A-Za-z0-9])")
_ENDSTREAM = re.compile(rb"endstream")


def ohne_bilddaten(roh: bytes) -> bytes:
    """The raw PDF bytes without the data of image streams (objects whose dictionary has `/Subtype /Image`): the
    data between `stream` and `endstream` is left out, the dictionary and everything else stay. Compressed pixels
    match short names by chance; what an image shows is checked by the final checks A and B (reading and OCR).
    Fail closed: a stream without its own object header or without `endstream` is kept whole."""
    teile: list[bytes] = []
    pos = suche = 0
    while (m := _STREAM.search(roh, suche)) is not None:
        ende = _ENDSTREAM.search(roh, m.end())
        if ende is None:
            break
        koepfe = list(_OBJ.finditer(roh, suche, m.start()))
        if koepfe and _BILD.search(roh, koepfe[-1].end(), m.start()):
            teile.append(roh[pos:m.end()])
            pos = ende.start()
        suche = ende.end()
    teile.append(roh[pos:])
    return b"".join(teile)


def inhalt(pfad: Path) -> str:
    """Everything a reader could get out of the file as text. PDF: text layer of every page plus the raw bytes
    (latin-1) without the data of image streams (`ohne_bilddaten`), so values in metadata, the info dictionary and
    all other streams are found too. PNG: nothing (the image content is checked by OCR). Other files: their text."""
    if not pfad.is_file():
        return ""
    endung = pfad.suffix.lower()
    if endung == ".pdf":
        pdf = pdfium.PdfDocument(str(pfad))
        try:
            text = "\n".join(seite.get_textpage().get_text_range() for seite in pdf)
        finally:
            pdf.close()
        return text + "\n" + ohne_bilddaten(pfad.read_bytes()).decode("latin-1")
    if endung == ".png":
        return ""
    return pfad.read_text(encoding="utf-8")


def treffer(text: str, werte: list[tuple[str, str]]) -> list[str]:
    """Kinds (`art`) of all values that occur in `text`, case-insensitive, regardless of their length. Fail closed:
    a very short value may also match random bytes by chance - that counts as a hit."""
    klein = text.lower()
    return sorted({art for art, wert in werte if wert.strip() and wert.lower() in klein})


def kunden_werte(kunde: db.Kunde) -> list[tuple[str, str]]:
    g = kunde.geburtsdatum
    namen = [kunde.vorname, kunde.nachname, f"{kunde.vorname} {kunde.nachname}",
             *re.split(r"[\s\-'’]+", f"{kunde.vorname} {kunde.nachname}")]
    daten = [g.strftime("%d.%m.%Y"), g.strftime("%d.%m.%y"), g.isoformat()]
    return [("Name", w) for w in namen if w.strip()] + [("Geburtsdatum", d) for d in daten]


def pdf_pruefen(pfad: Path, kunde: db.Kunde) -> list[str]:
    """Release gate: kinds of customer data found anywhere in the written PDF (empty list = clean)."""
    text = inhalt(pfad)
    return sorted(set(echtwerte_im_text(text, kunde)) | set(treffer(text, kunden_werte(kunde))))
