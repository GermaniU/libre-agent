"""get_current_datetime spells out the weekday (small models miscompute it from ISO).

The tool reports LOCAL time (``datetime.now().astimezone()``), so the expected values are
derived from the runner's timezone instead of hardcoding one (CI runs in UTC).
"""
from datetime import datetime, timedelta, timezone

import tools

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]


def test_incluye_dia_de_semana_y_mes(monkeypatch):
    fixed = datetime(2026, 12, 7, 1, 49, tzinfo=timezone(timedelta(hours=-6)))

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    import datetime as dt_mod
    monkeypatch.setattr(dt_mod, "datetime", FakeDT)
    out = tools.get_current_datetime()

    local = fixed.astimezone()  # same conversion the tool does, in the runner's timezone
    assert out.startswith(local.isoformat(timespec="seconds"))
    assert f"{DIAS[local.weekday()]} {local.day} de {MESES[local.month - 1]} de {local.year}" in out
    assert f"{local:%H:%M}" in out
