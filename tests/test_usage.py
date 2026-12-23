from types import SimpleNamespace

from sqlalchemy import select

from app import usage
from app.config import settings
from app.db import SessionLocal
from app.models import ApiUsage, Setting
from tests.conftest import page_csrf


def fake_msg(model="claude-haiku-5-5", i=1000, o=500):
    return SimpleNamespace(model=model, usage=SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=0,
                                                              cache_creation_input_tokens=0, server_tool_use=None))


def test_record_message_books_cost():
    usage.record_message("inbox_reply", fake_msg(), settings)
    with SessionLocal() as db:
        row = db.scalars(select(ApiUsage)).one()
    assert (row.provider, row.task, row.model, row.input_tokens, row.output_tokens) == ("anthropic", "inbox_reply", "claude-haiku-5-5", 1000, 500)
    assert abs(row.cost_eur - (1000 * 0.10 + 500 * 0.50) / 1e6 * settings.usd_eur) < 1e-9


def test_record_never_raises():
    usage.record_message("x", object(), settings)  # no usage attribute


def test_model_routing_defaults_and_choice(monkeypatch):
    assert usage.model_for("inbox_reply") == "claude-haiku-5-5"
    assert usage.model_for("report") == settings.claude_model
    monkeypatch.setenv("MODEL_REPORT", "claude-sonnet-5-5")
    assert usage.model_for("report") == "claude-sonnet-5-5"
    with SessionLocal() as db:
        db.add(Setting(key="model.report", value="claude-opus-5-5"))
        db.commit()
    assert usage.model_for("report") == "claude-opus-5-5"  # the owner's choice wins


def test_admin_page_and_model_change(logged_in):
    usage.record("report", "claude-opus-5-5", 1.0, settings, input_tokens=10)
    page = logged_in.get("/admin/api-kosten")
    assert page.status_code == 200 and "report" in page.text and "API-Kosten" in page.text
    r = logged_in.post("/admin/api-kosten/modell", data={"task": "inbox_reply", "model": "claude-sonnet-5-5", "csrf": page_csrf(logged_in)})
    assert r.status_code == 303
    assert usage.model_for("inbox_reply") == "claude-sonnet-5-5"
    r = logged_in.post("/admin/api-kosten/modell", data={"task": "inbox_reply", "model": "", "csrf": page_csrf(logged_in)})
    assert usage.model_for("inbox_reply") == "claude-haiku-5-5"
    bad = logged_in.post("/admin/api-kosten/modell", data={"task": "nope", "model": "x", "csrf": page_csrf(logged_in)})
    assert bad.status_code == 400


def test_manual_booking_and_login_required(client, logged_in):
    r = logged_in.post("/admin/api-kosten/buchen", data={"provider": "Google-Flow", "task": "video", "eur": "9.99",
                                                        "note": "Abo", "csrf": page_csrf(logged_in)})
    assert r.status_code == 303
    with SessionLocal() as db:
        row = db.scalars(select(ApiUsage)).one()
    assert (row.provider, row.cost_eur) == ("google-flow", 9.99)


def test_page_needs_login(client):
    assert client.get("/admin/api-kosten").status_code in (302, 303, 401)
