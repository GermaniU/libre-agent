"""get_current_datetime spells out the weekday (small models miscompute it from ISO)."""
from datetime import datetime, timedelta, timezone

import tools


def test_incluye_dia_de_semana_y_mes(monkeypatch):
    fixed = datetime(2026, 12, 7, 1, 49, tzinfo=timezone(timedelta(hours=-6)))

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    import datetime as dt_mod
    monkeypatch.setattr(dt_mod, "datetime", FakeDT)
    out = tools.get_current_datetime()
    assert out.startswith("2026-12-07T01:49:00-06:00")
    assert "lunes 7 de diciembre de 2026" in out
    assert "01:49" in out
