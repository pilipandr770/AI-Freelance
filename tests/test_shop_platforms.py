"""Shop-Umzug: platform dialects and the CSV export path. All shop data here is invented."""
import json

import httpx
import pytest

from app.knowledge import services_text
from app.config import settings
from app.orders import shop_csv, shop_import, sitecheck, uploads

from tests.test_orders import csrf, last_order, setting
from tests.test_shop_import import FORM, PATH


def ld(node: dict) -> str:
    return f'<html><script type="application/ld+json">{json.dumps(node)}</script></html>'


def one(node: dict) -> dict:
    found = shop_import._jsonld_products(ld(node))
    return shop_import._page_product(found[0], "https://alt.example/x")


def test_shopware_variant_group_and_staggered_price():
    p = one({"@type": "ProductGroup", "name": "Tasse", "description": "Ton", "image": ["https://alt.example/g.jpg"],
             "category": ["Home > Küche > Tassen"], "hasVariant": [{"@type": "Product", "name": "Tasse", "sku": "SW-1",
             "offers": {"@type": "AggregateOffer", "lowPrice": 8, "highPrice": 10.5, "priceCurrency": "EUR"}}]})
    assert (p["price"], p["sku"], p["category"], p["varianten"]) == (10.5, "SW-1", "Tassen", True)
    assert p["images"] == ["https://alt.example/g.jpg"]


def test_strikethrough_prestashop_large_image_and_wix_offers():
    p = one({"@type": "Product", "name": "A", "offers": {"price": "9.90", "priceSpecification": {
        "priceType": "https://schema.org/StrikethroughPrice", "price": 12}}})
    assert (p["price"], p["old_price"]) == (9.9, 12.0)
    p = one({"@type": "Product", "name": "B", "image": "https://alt.example/small.jpg",
             "offers": {"price": "5", "image": ["https://alt.example/large.jpg"]}})
    assert p["images"] == ["https://alt.example/large.jpg"]
    p = one({"@type": "Product", "name": "C", "Offers": {"price": "7", "priceCurrency": "EUR"},
             "image": [{"@type": "ImageObject", "contentUrl": "https://static.wixstatic.com/media/c.jpg"}]})
    assert p["price"] == 7 and p["images"] == ["https://static.wixstatic.com/media/c.jpg"]


def test_no_zero_prices_and_no_duplicate_sku():
    base = {"url": "", "varianten": False}
    source = {"products": [{**base, "name": "A", "price": 5, "sku": "A220"}, {**base, "name": "B", "price": 9, "sku": "a220"},
                           {**base, "name": "C", "price": 0, "sku": "C1"}, {**base, "name": "D", "price": None, "sku": ""},
                           {**base, "name": "E", "price": 1, "sku": "A220-2"}]}
    notes = "\n".join(shop_import.prepare_products(source))
    assert [p["name"] for p in source["products"]] == ["A", "B", "E"]
    assert [p["sku"] for p in source["products"]] == ["A220", "a220-3", "A220-2"]
    assert "Ohne Preis" in notes and "C; D" in notes
    with pytest.raises(shop_import.ShopImportError):
        shop_import.prepare_products({"products": [{**base, "name": "C", "price": None, "sku": ""}]})


@pytest.mark.parametrize("text,value", [("12,50 €", 12.5), ("1.234,56", 1234.56), ("1,234.56", 1234.56),
                                        ("9.9", 9.9), ("auf Anfrage", None), ("", None), ("-3", None)])
def test_price_formats(text, value):
    assert shop_csv.price_value(text) == value


def test_shopify_export():
    s = shop_csv.parse(b"Handle,Title,Body (HTML),Type,Variant SKU,Variant Price,Variant Compare At Price,Image Src,Status\n"
                       b"cup,Cup,<p>Nice</p>,Cups,C-1,10.00,12.00,https://cdn.example/1.jpg,active\n"
                       b"cup,,,,C-2,14.00,,https://cdn.example/2.jpg,\n")
    (p,) = s["products"]
    assert (s["platform"], p["price"], p["old_price"], p["long"], p["varianten"]) == ("Shopify-CSV", 10, 12, "Nice", True)
    assert len(p["images"]) == 2


def test_woocommerce_german_export_with_variations():
    s = shop_csv.parse("ID,Typ,Artikelnummer,Name,Regulärer Preis,Angebotspreis,Kategorien,Bilder,Übergeordnetes Produkt\n"
                       "1,simple,S1,Kanne,\"20,00\",\"15,00\",\"Küche > Kannen, Sale\",https://alt.example/k.jpg,\n"
                       "2,variable,V1,Shirt,,,Mode,,\n"
                       "3,variation,V1-S,Shirt S,18,,,,V1\n".encode())
    kanne, shirt = s["products"]
    assert (kanne["price"], kanne["old_price"], kanne["category"]) == (15, 20, "Kannen")
    assert (shirt["name"], shirt["price"]) == ("Shirt", 18)


def test_wix_export():
    s = shop_csv.parse(b"handleId,fieldType,name,description,productImageUrl,collection,sku,price,surcharge,visible,discountMode,discountValue\n"
                       b"p1,Product,Ring,Gold,abc_1~mv2.jpg;abc_2.png,Schmuck;Neu,R1,100,,true,PERCENT,10\n"
                       b"p1,Variant,,,,,R1-S,,5,true,,\n")
    (p,) = s["products"]
    assert (s["platform"], p["price"], p["old_price"], p["category"]) == ("Wix-CSV", 90, 100, "Schmuck")
    assert p["images"][0] == "https://static.wixstatic.com/media/abc_1~mv2.jpg"


def test_generic_export_cp1252_net_prices_and_ignored_columns():
    s = shop_csv.parse("Artikelnummer;Bezeichnung;Nettopreis;Kunde E-Mail\nA1;Öl;4,20;x@y.example\n".encode("cp1252"))
    assert s["products"][0]["name"] == "Öl" and "Nettopreise" in s["notes"][0]
    assert "x@y.example" not in json.dumps(s)


@pytest.mark.parametrize("raw", [b"a,b\n1,2\n", b"name,price\n", b"PK\x00\x01name,price\n", b"x" * (shop_csv.MAX_BYTES + 1)])
def test_bad_files_are_refused(raw):
    with pytest.raises(shop_import.ShopImportError):
        shop_csv.parse(raw)


def test_order_with_export_and_without_address(logged_in):
    with setting(smartshop_domain="shop.example"):
        data = {k: v for k, v in FORM.items() if k != "alt_shop_url"}
        r = logged_in.post("/auftrag", data={**data, "csrf": csrf(logged_in, PATH)})
        assert "eine CSV-Datei hochladen" in r.text and last_order() is None
        r = logged_in.post("/auftrag", data={**data, "csrf": csrf(logged_in, PATH)},
                       files={"export_csv": ("p.csv", b"name;price;email\nTeller;9,90;a@b.example\n", "text/csv")})
        order = last_order()
        assert order, r.text[r.text.find('class="error"'):][:300]
        assert "1 Produkte" in order.inputs_json
        stored = (uploads.order_dir(order.id) / shop_import.EXPORT_FILE).read_text()
        assert "Teller" in stored and "a@b.example" not in stored
        source = shop_import.read_export({"_order_id": order.id}, None)
        assert source["products"][0]["price"] == 9.9


def test_felix_knows_the_platforms():
    text = services_text(settings)
    assert "Wix" in text and "Gambio" in text and "CSV" in text


def test_breadcrumb_inside_the_product_does_not_name_it():
    """Shape seen on a Shopware 6 demo storefront: breadcrumb list inside the Product item."""
    html = ('<div itemscope itemtype="https://schema.org/Product">'
            '<ol itemscope itemtype="https://schema.org/BreadcrumbList"><li itemprop="itemListElement" itemscope '
            'itemtype="https://schema.org/ListItem"><span itemprop="name">Home</span></li></ol>'
            '<div itemprop="brand" itemscope itemtype="https://schema.org/Brand"><meta itemprop="name" content="Marke"></div>'
            '<h1 itemprop="name">Wollpullover</h1><div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
            '<meta itemprop="price" content="89"><meta itemprop="priceCurrency" content="EUR"></div>'
            '<span itemprop="sku">MOD-1</span></div>')
    md = shop_import._microdata_product(html)
    assert (md["name"], md["price"], md["sku"]) == ("Wollpullover", "89", "MOD-1")


def test_shop_without_sitemap_is_walked_by_links_without_private_pages():
    seen = []

    def handler(request):
        p = request.url.path
        seen.append(p)
        if p == "/":
            return httpx.Response(200, text='<a href="/3-tassen">Tassen</a><a href="/warenkorb">Korb</a>'
                                            '<a href="/login">Login</a><a href="https://other.example/x.html">x</a>')
        if p == "/3-tassen":
            return httpx.Response(200, text='<a href="/19-tasse.html">Tasse</a><a href="/3-tassen?order=price">sort</a>')
        if p == "/19-tasse.html":
            return httpx.Response(200, text=ld({"@type": "Product", "name": "Tasse", "offers": {"price": "16.68"}}))
        return httpx.Response(404)

    f = sitecheck.Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), resolver=lambda h: None)
    src = shop_import.collect("https://alt.example/", f)
    assert [(p["name"], p["price"]) for p in src["products"]] == [("Tasse", 16.68)]
    assert not {"/warenkorb", "/login", "/x.html"} & set(seen)
