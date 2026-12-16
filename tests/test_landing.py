import io
import json
import re
import zipfile
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from PIL import Image

from app.config import settings
from app.main import app
from app.orders import landing, uploads
from tests.test_orders import csrf, last_order, setting

PATH = "/auftrag?service=landingpage"
SITE = """<!DOCTYPE html><html lang="de"><head><title>Malerbetrieb Muster in Frankfurt – Farbe mit Sorgfalt</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Malerbetrieb Muster in Frankfurt: Innenanstrich, Fassaden und Tapezierarbeiten. Sauber, termintreu und mit fairer Beratung vor Ort. Jetzt anfragen.">
<link rel="stylesheet" href="style.css"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">
<script>alert(1)</script><script type="application/ld+json">{"@type":"LocalBusiness"}</script></head>
<body><h1 onclick="steal()">Farbe mit Sorgfalt</h1><img src="img/01-logo.webp" alt="Logo" width="10" height="10">
<a href="javascript:alert(2)">x</a><iframe src="https://maps.example"></iframe>
<footer><a href="impressum.html">Impressum</a> <a href="datenschutz.html">Datenschutz</a></footer></body></html>"""
CSS = "@import url('https://fonts.googleapis.com/x');\nbody{background:url(https://evil.example/a.png)}\n.legal{max-width:60ch}"
RAW = f"=== FILE: index.html ===\n```html\n{SITE}\n```\n=== FILE: style.css ===\n{CSS}\n=== FILE: notizen.md ===\nIdee: ruhig."


def png(size=(40, 30), color=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- pure functions

def test_split_and_sanitize():
    files = landing.split_files(RAW)
    assert files["index.html"].startswith("<!DOCTYPE html>") and "notizen.md" in files
    clean, removed = landing.sanitize(files["index.html"])
    assert "alert(1)" not in clean and "onclick" not in clean and "javascript:" not in clean
    assert "<iframe" not in clean and "googleapis" not in clean
    assert "application/ld+json" in clean  # structured data stays
    assert len(removed) == 5
    css, removed_css = landing.sanitize_css(files["style.css"])
    assert "googleapis" not in css and "evil.example" not in css and ".legal" in css and removed_css


def test_split_requires_both_files():
    with pytest.raises(RuntimeError):
        landing.split_files("=== FILE: index.html ===\n<html></html>")


def test_impressum_escapes_and_fills():
    page = landing.impressum({"firma": "Muster <GmbH>", "inhaber": "Max Muster", "anschrift": "Weg 1\n60311 Frankfurt",
                              "kontakt_email": "info@muster.de", "registergericht": "AG Frankfurt", "registernummer": "HRB 1"})
    assert "Muster &lt;GmbH&gt;" in page and "60311 Frankfurt" in page and "HRB 1" in page and "§ 5 DDG" in page
    assert 'href="style.css"' in page and 'class="legal"' in page


def test_self_check_finds_problems():
    notes = landing.self_check("<html><title>x</title><body><h1>a</h1><h1>b</h1><img src='img/02-x.webp'>"
                               "<p>[Öffnungszeiten ergänzen]</p></body></html>", [{"name": "01-logo.webp"}])
    text = " ".join(notes)
    assert "H1" in text and "alt" in text and "01-logo.webp" in text and "02-x.webp" in text and "Öffnungszeiten" in text


def test_upload_reencodes_and_rejects_garbage():
    name, data, size = uploads.process(png((3000, 1500)), "Mein Logo!.PNG", 1)
    assert name == "01-mein-logo.webp" and size == (1600, 800)
    assert Image.open(io.BytesIO(data)).format == "WEBP"
    with pytest.raises(uploads.UploadError):
        uploads.process(b"<?php echo 1; ?>", "shell.png", 2)
    gif = io.BytesIO()
    Image.new("RGB", (5, 5)).save(gif, "GIF")
    with pytest.raises(uploads.UploadError):
        uploads.process(gif.getvalue(), "a.gif", 3)
    assert uploads.read(1, "../../etc/passwd") is None


def test_run_sends_images_and_sanitizes(tmp_path):
    with setting(data_dir=str(tmp_path)):
        imgs = uploads.save_all(7, [("logo.png", png())])
        seen = []

        @contextmanager
        def stream(**kw):
            seen.append(kw)
            usage = SimpleNamespace(input_tokens=20_000, output_tokens=30_000, cache_read_input_tokens=0,
                                    cache_creation_input_tokens=0, server_tool_use=None)
            yield SimpleNamespace(get_final_message=lambda: SimpleNamespace(
                stop_reason="end_turn", model="claude-opus-5-5", usage=usage, content=[SimpleNamespace(type="text", text=RAW)]))
        client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
        inputs = {"_order_id": 7, "firma": "Malerbetrieb Muster", "inhaber": "Max Muster", "anschrift": "Weg 1",
                  "kontakt_email": "info@muster.de", "branche": "Maler", "leistungen": "Streichen", "bilder": imgs}
        notes, usage, files = landing.run(inputs, settings, client=client)
    content = seen[0]["messages"][0]["content"]
    assert any(b["type"] == "image" for b in content) and "frontend-design" in seen[0]["system"]
    assert seen[0]["max_tokens"] == 64000
    assert set(files) == {"index.html", "style.css", "impressum.html", "datenschutz.html"}
    assert "alert(1)" not in files["index.html"] and usage["sanitized"]
    assert notes == "Idee: ruhig."


# ---------------------------------------------------------------- full flow

FORM = {"service": "landingpage", "name": "Max Muster", "email": "max@muster.de", "firma": "Malerbetrieb Muster",
        "inhaber": "Max Muster", "anschrift": "Weg 1\n60311 Frankfurt", "kontakt_email": "info@muster.de",
        "branche": "Malerbetrieb", "leistungen": "Innen- und Fassadenanstrich", "consent_agb": "1",
        "consent_datenschutz": "1", "consent_ki": "1", "consent_unternehmer": "1", "consent_rechte": "1",
        "consent_rechtstexte": "1"}


@pytest.fixture
def landing_runner():
    calls = []

    def runner(inputs):
        calls.append(inputs)
        version = "v2" if "_revision" in inputs else "v1"
        return (f"Notiz {version}", {"models": ["claude-opus-5-5"], "api_cost_usd": 0.5, "api_cost_eur": 0.46,
                                     "sanitized": [], "self_check": []},
                {"index.html": f"<html><body><h1>{version}</h1><img src='img/01-logo.webp' alt='Logo'></body></html>",
                 "style.css": "h1{color:red}", "impressum.html": "<html>Impressum</html>",
                 "datenschutz.html": "<html>DS</html>"})
    app.state.order_runners = {"landingpage": runner}
    yield calls
    del app.state.order_runners


def test_landing_flow(logged_in, landing_runner):
    c = logged_in
    page = c.get(PATH).text
    assert 'enctype="multipart/form-data"' in page and "consent_rechtstexte" in page and 'name="url"' not in page
    r = c.post("/auftrag", data={**FORM, "csrf": csrf(c, PATH)},
               files=[("bilder", ("logo.png", png(), "image/png"))])
    assert r.status_code == 303, r.text[:500]
    order = last_order()
    inputs = json.loads(order.inputs_json)
    assert inputs["bilder"][0]["name"] == "01-logo.webp" and "url" not in inputs
    status_page = r.headers["location"]

    tok = c.csrf
    c.post(f"/admin/orders/{order.id}/quote", data={"csrf": tok})
    c.post(f"/admin/orders/{order.id}/mark-paid", data={"csrf": tok})
    assert last_order().status == "review" and landing_runner[0]["_order_id"] == order.id
    assert c.get(f"{status_page}/website/index.html").status_code == 404  # client sees nothing before review

    prev = c.get(f"/admin/orders/{order.id}/website/index.html")
    assert prev.status_code == 200 and "v1" in prev.text
    assert "sandbox" in prev.headers["content-security-policy"] and prev.headers["x-frame-options"] == "SAMEORIGIN"
    assert c.get(f"/admin/orders/{order.id}/website/img/01-logo.webp").headers["content-type"] == "image/webp"
    assert "site-preview" in c.get(f"/admin/orders/{order.id}").text

    # owner edits the HTML; the same sanitizer applies
    c.post(f"/admin/orders/{order.id}/result", data={"csrf": tok, "result_md": "Notiz", "review_minutes": "40",
                                                     "index_html": "<h1>v1 fixed</h1><script>x()</script>",
                                                     "style_css": "h1{color:blue}"})
    c.post(f"/admin/orders/{order.id}/deliver", data={"csrf": tok})
    assert "v1 fixed" in c.get(f"{status_page}/website/index.html").text
    z = zipfile.ZipFile(io.BytesIO(c.get(f"{status_page}/website.zip").content))
    assert set(z.namelist()) == {"index.html", "style.css", "impressum.html", "datenschutz.html", "img/01-logo.webp"}
    assert "<script>" not in z.read("index.html").decode()

    page = c.get(status_page).text
    t = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    assert "Änderung anfragen" in page
    c.post(f"{status_page}/aenderung", data={"csrf": t, "feedback": "Bitte das Logo größer und mehr Blau."})
    assert last_order().status == "revision" and "Änderungswunsch" in c.get(status_page).text
    c.post(f"/admin/orders/{order.id}/run", data={"csrf": tok})
    o = last_order()
    assert o.status == "review" and landing_runner[1]["_revision"]["feedback"].startswith("Bitte das Logo")
    assert "v1 fixed" in landing_runner[1]["_revision"]["index_html"]
    assert json.loads(o.usage_json)["previous_runs_cost_usd"] == 0.5
    c.post(f"/admin/orders/{order.id}/deliver", data={"csrf": tok})
    assert last_order().revision_note == ""
    page = c.get(status_page).text
    assert "Änderung anfragen" not in page  # the one included revision is used
    assert c.post(f"{status_page}/aenderung", data={"csrf": t, "feedback": "Noch eine Änderung bitte."}).status_code == 400


def test_landing_rejects_bad_upload(client):
    with setting(orders_enabled=True):
        r = client.post("/auftrag", data={**FORM, "csrf": csrf(client, PATH)},
                        files=[("bilder", ("x.png", b"not an image", "image/png"))])
    assert "kein gültiges Bild" in r.text and last_order() is None


def test_landing_requires_fields(client):
    with setting(orders_enabled=True):
        r = client.post("/auftrag", data={**FORM, "firma": "", "csrf": csrf(client, PATH)})
    assert "Pflichtfelder" in r.text and last_order() is None
