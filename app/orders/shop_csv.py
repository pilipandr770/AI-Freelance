"""Product export (CSV) as the second way into "Shop-Umzug", for shops that cannot be read from outside.

Understands the exports of Shopify, WooCommerce, Wix and, by column names, most others (Shopware, Gambio,
PrestaShop, own lists). Only the product columns listed in COLUMNS are read; everything else in the file is
ignored and never stored, so an export that carries more than products does not end up on our server.
"""
import csv
import io
import re

from .shop_import import ShopImportError, _https_image, clean_text

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
WIX_MEDIA = "https://static.wixstatic.com/media/"

# our field -> column names (lower case, without punctuation), the first one present wins
COLUMNS = {
    "name": ("title", "name", "productname", "produktname", "artikelname", "bezeichnung", "productsnamede",
             "productsname", "nameatde", "namede"),
    "handle": ("handle", "urlhandle", "handleid"),
    "rowtype": ("fieldtype", "type", "typ"),
    "sku": ("sku", "variantsku", "artikelnummer", "productnumber", "reference", "referenz", "pmodel", "artnr", "artikelnr"),
    "price": ("price", "variantprice", "regularprice", "regulärerpreis", "preis", "pricegross", "bruttopreis",
              "preisbrutto", "pricetaxincl", "preisinklmwst"),
    "price_net": ("priceexclvat", "pricetaxexcl", "preisexklmwst", "nettopreis", "preisnetto", "ppricenotax",
                  "pricenet", "ppriceb10"),
    "sale": ("saleprice", "angebotspreis"),
    "compare": ("compareatprice", "variantcompareatprice", "streichpreis", "listprice", "uvp"),
    "discount_mode": ("discountmode",),
    "discount_value": ("discountvalue",),
    "currency": ("currency", "währung"),
    "short": ("shortdescription", "kurzbeschreibung", "productsshortdescriptionde"),
    "long": ("description", "beschreibung", "bodyhtml", "descriptionde", "productsdescriptionde"),
    "category": ("productcategory", "categories", "kategorien", "kategorie", "category", "collection", "type"),
    "images": ("productimageurl", "imagesrc", "images", "bilder", "imageurl", "image", "bildurl", "productsimage"),
    "visible": ("status", "published", "veröffentlicht", "publishedononlinestore", "visible", "active", "aktiv"),
}
HIDDEN = {"0", "-1", "false", "draft", "archived", "no", "nein"}


def _key(header: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", "", (header or "").lower())


def price_value(v: str) -> float | None:
    """'12,50 €', '1.234,56', '1,234.56', '9.9' → float; anything else (also 'auf Anfrage') → None."""
    s = re.sub(r"(?i)eur|€|\$|chf|\s", "", v or "")
    if not re.fullmatch(r"\d[\d.,']*", s):
        return None
    s = s.replace("'", "")
    if "," in s and "." in s:
        thousands = "." if s.rfind(",") > s.rfind(".") else ","
        s = s.replace(thousands, "")
    elif s.count(",") > 1 or s.count(".") > 1:
        s = s.replace(",", "").replace(".", "")
    x = float(s.replace(",", "."))
    return round(x, 2) if x <= 1_000_000 else None


def _images(cell: str, wix: bool) -> list[str]:
    out = []
    for part in re.split(r"\s*[;|]\s*|,\s*(?=https?://)|\s+(?=https?://)", cell or ""):
        part = part.strip()
        if wix and part and "://" not in part and re.fullmatch(r"[A-Za-z0-9_~.-]+", part):
            part = WIX_MEDIA + part
        if _https_image(part):
            out.append(part)
    return out[:3]


def _category(cell: str) -> str:
    first = re.split(r"[,;|]", cell or "")[0]
    return clean_text(first.split(">")[-1], 100)


def _rows(raw: bytes) -> tuple[list[str], list[list[str]]]:
    if len(raw) > MAX_BYTES:
        raise ShopImportError("Die CSV-Datei ist größer als 2 MB.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    if "\x00" in text:
        raise ShopImportError("Das ist keine CSV-Textdatei. Bitte den Export als CSV speichern.")
    head = text.split("\n", 1)[0]
    delimiter = max((";", ",", "\t", "|"), key=head.count)
    try:
        rows = []
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            rows.append(row)
            if len(rows) > MAX_ROWS:
                break
    except csv.Error as exc:
        raise ShopImportError("Die CSV-Datei konnte nicht gelesen werden.") from exc
    if len(rows) < 2:
        raise ShopImportError("Die CSV-Datei enthält keine Produktzeilen.")
    return rows[0], rows[1:]


def parse(raw: bytes) -> dict:
    """The export as the same source structure collect() returns."""
    header, rows = _rows(raw)
    keys = [_key(h) for h in header]
    col = {field: next((keys.index(n) for n in names if n in keys), None) for field, names in COLUMNS.items()}
    if col["name"] is None or (col["price"] is None and col["price_net"] is None):
        raise ShopImportError("In der CSV-Datei fehlen die Spalten für Produktname und Preis.")
    wix = "handleid" in keys and "fieldtype" in keys
    shopify = col["handle"] is not None and not wix
    net = col["price"] is None
    price_col = "price_net" if net else "price"

    products: list[dict] = []
    by_handle: dict[str, dict] = {}
    parents: dict[str, dict] = {}  # WooCommerce: variations point to their parent by "id:N" or its SKU
    ids = keys.index("id") if "id" in keys else None
    parent_col = next((keys.index(n) for n in ("parent", "übergeordnetesprodukt") if n in keys), None)
    for row in rows:
        def cell(field):
            i = col[field]
            return row[i].strip() if i is not None and i < len(row) else ""

        handle = cell("handle")
        rowtype = cell("rowtype").lower()
        price = price_value(cell(price_col))
        variant_of = None
        if shopify and handle in by_handle:  # further variants and images of the same product
            variant_of = by_handle[handle]
        elif wix and rowtype == "variant":
            variant_of = by_handle.get(handle)
            price = None  # Wix gives a surcharge here, not a price
            if variant_of:
                variant_of["varianten"] = True
                continue
        elif rowtype == "variation":
            ref = row[parent_col].strip() if parent_col is not None and parent_col < len(row) else ""
            variant_of = parents.get(ref)
            if variant_of is None:
                continue
        if variant_of is not None:
            variant_of["images"] = (variant_of["images"] + _images(cell("images"), wix))[:3]
            if price:
                if variant_of["price"] and price != variant_of["price"]:
                    variant_of["varianten"] = True
                variant_of["price"] = variant_of["price"] or price
            continue
        name = clean_text(cell("name"), 200)
        if not name:
            continue
        old = price_value(cell("compare"))
        sale = price_value(cell("sale"))
        if sale and price and sale < price:
            price, old = sale, price
        discount = price_value(cell("discount_value"))
        if price and discount:
            lower = price * (1 - discount / 100) if cell("discount_mode").upper() == "PERCENT" else price - discount
            if 0 < lower < price:
                price, old = round(lower, 2), price
        p = {"name": name, "price": price, "old_price": old if old and price and old > price else None,
             "currency": cell("currency")[:3].upper(), "sku": cell("sku")[:64],
             "short": clean_text(cell("short"), 600), "long": clean_text(cell("long"), 6000),
             "category": _category(cell("category")), "url": "", "images": _images(cell("images"), wix),
             "in_stock": None, "hidden": cell("visible").lower() in HIDDEN}
        products.append(p)
        if handle:
            by_handle[handle] = p
        if p["sku"]:
            parents[p["sku"]] = p
        if ids is not None and ids < len(row):
            parents["id:" + row[ids].strip()] = p

    hidden = sum(1 for p in products if p.pop("hidden"))  # counted for the note below
    if not products:
        raise ShopImportError("In der CSV-Datei wurden keine Produkte gefunden.")
    for i, p in enumerate(products, 1):
        p["id"] = f"p{i}"
    notes = []
    if net:
        notes.append("**Die CSV-Datei enthält nur Nettopreise.** Sie wurden unverändert übernommen: bitte vor dem "
                     "Freischalten die Mehrwertsteuer aufschlagen.")
    if hidden:
        notes.append(f"{hidden} Produkte waren im alten Shop ausgeblendet oder Entwurf; sie sind mit im Plan.")
    platform = "Wix-CSV" if wix else "Shopify-CSV" if shopify else "CSV-Export"
    return {"origin": "CSV-Datei", "platform": platform, "products": products, "notes": notes,
            "home": {"title": "", "description": "", "lang": "", "text": ""}, "pages": []}
