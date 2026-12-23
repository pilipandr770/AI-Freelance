import os
import time
from dataclasses import replace

import pytest

from app import monitor, usage
from app.config import settings
from app.models import ApiUsage, Setting
from app.db import SessionLocal
from app.orders import mailer


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subj, body: sent.append((to, subj)) or True)
    return sent


def _book(eur):
    usage.record("report", "m", eur / settings.usd_eur)


def test_under_cap_passes_and_no_cap_means_off(mails):
    usage.check_budget("report", replace(settings, api_daily_cap_eur=10, api_monthly_cap_eur=100))
    _book(500)
    usage.check_budget("report", replace(settings, api_daily_cap_eur=0, api_monthly_cap_eur=0))
    assert mails == []


def test_warns_at_80_percent_once_and_stops_at_100(mails):
    s = replace(settings, api_daily_cap_eur=10, api_monthly_cap_eur=0)
    _book(8.5)
    usage.check_budget("report", s)
    usage.check_budget("report", s)
    assert len(mails) == 1 and "80" in mails[0][1]
    _book(2)
    with pytest.raises(usage.BudgetExceeded):
        usage.check_budget("report", s)
    assert len(mails) == 2 and "erreicht" in mails[1][1]


def test_monthly_cap_stops(mails):
    _book(120)
    with pytest.raises(usage.BudgetExceeded):
        usage.check_budget("report", replace(settings, api_daily_cap_eur=0, api_monthly_cap_eur=100))


def test_shorten_returns_empty_when_over_budget(monkeypatch):
    from app.inbox import replier
    monkeypatch.setattr(usage, "check_budget", lambda *a, **k: (_ for _ in ()).throw(usage.BudgetExceeded("x")))
    assert replier.shorten("Hallo", settings) == ""


def test_backup_status(tmp_path):
    assert monitor.backup_status("")[0] is True
    assert monitor.backup_status(str(tmp_path))[0] is False
    f = tmp_path / "felix-20260101-030000.sql.gz"
    f.write_bytes(b"x")
    assert monitor.backup_status(str(tmp_path))[0] is True
    old = time.time() - 40 * 3600
    os.utime(f, (old, old))
    ok, text = monitor.backup_status(str(tmp_path))
    assert ok is False and "alt" in text


def test_backup_alert_once_per_day(monkeypatch, mails, tmp_path):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    assert monitor.check_backup() is False
    monitor.check_backup()
    assert len(mails) == 1
    with SessionLocal() as db:
        assert db.get(Setting, "alert.backup") is not None
