"""Test fitur produk: modal minimum, ringkasan hari ini, gerbang kelulusan, Telegram, pajak, profil."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from forex_agent import brief, notify, reporting
from forex_agent.capital import capital_table, min_capital
from forex_agent.config import apply_profile
from forex_agent.journal import Journal, now_iso, reset_paper_account
from forex_agent.readiness import current_stage, gate, scorecard
from forex_agent.risk import RiskManager
from forex_agent.strategy import Signal


def _acct(eq=10_000):
    return {"equity": eq, "peak_equity": eq, "day_start_equity": eq}


def test_min_lot_rejects_small_account_instead_of_overrisking(cfg):
    rm = RiskManager(cfg)
    sig = Signal("EURUSD", "BUY", 1.10, stop=1.08, atr=0.006, trend_score=1.0)  # stop 200 pip
    d = rm.evaluate(sig, _acct(1_000), [], lambda p: None)  # 0,5% x 1000 = $5 < 1000 unit x 0.02 = $20
    assert not d.approved and "Modal belum cukup" in d.reasons[-1]
    d = rm.evaluate(sig, _acct(10_000), [], lambda p: None)
    assert d.approved and d.units % 1000 == 0 and d.risk_amount <= 50 + 1e-9


def test_min_capital_formula():
    need = min_capital("EURUSD", 1.10, 0.02, 0.005, 1000, lambda p: None)
    assert need == pytest.approx(1000 * 0.02 / 0.005)


def test_capital_table_uses_research_snapshot(cfg):
    rep = {"pairs": {"EURUSD": {"status": "watch", "params": {"stop_atr": 3.0},
                                "snapshot": {"price": 1.10, "atr": 0.006}}}}
    rows = capital_table(rep, cfg, lambda p: None, equity=5_000)
    assert rows[0]["modal_minimum"] == pytest.approx(1000 * 0.018 / 0.0025)
    assert rows[0]["cukup"] is False


def test_trigger_text_plain_language():
    a = {"pair": "USDCAD", "sinyal": "HOLD", "boleh_trade": True, "arah": "naik", "pemicu_buy": 1.4481,
         "jarak_buy_atr": 0.6}
    assert "BUY bila harga TUTUP di atas 1.4481" in brief.trigger_text(a)
    assert "tidak lolos" in brief.trigger_text({**a, "boleh_trade": False})


def test_today_flags_stale_agent_and_pending(cfg):
    j = Journal(cfg["paths"]["db_abs"])
    j.set("heartbeat", (datetime.now(timezone.utc) - timedelta(hours=10)).isoformat())
    j.add_signal({"pair": "USDCAD", "action": "BUY", "price": 1.4, "stop": 1.38}, "pending", [], 1000, 10)
    items = brief.today(j, cfg, _acct(), None, [])
    levels = [lvl for lvl, _ in items]
    assert "warn" in levels and "action" in levels
    assert any("menunggu persetujuan" in t for _, t in items)


def test_scorecard_r_multiples():
    trades = [{"status": "closed", "pnl": 20, "risk_amount": 10, "pair": "A", "exit_time": "2026-01-02", "broker": "paper"},
              {"status": "closed", "pnl": -10, "risk_amount": 10, "pair": "A", "exit_time": "2026-01-03", "broker": "paper"}]
    sc = scorecard(trades)
    assert sc["trades"] == 2 and sc["avg_r"] == pytest.approx(0.5) and sc["win_rate"] == 0.5
    assert sc["profit_factor"] == pytest.approx(2.0)


def test_gate_requires_broker_confirmation_for_live(cfg):
    j = Journal(cfg["paths"]["db_abs"])
    g = gate(cfg, j, "demo", None, 10_000, None)
    assert g["next"] == "live" and not g["passed"]
    assert any("TERTULIS" in c["kriteria"] and not c["ok"] for c in g["criteria"])
    assert current_stage(cfg, False) == "paper"


class FakeTG:
    def __init__(self, updates):
        self.updates, self.sent = updates, []

    def __call__(self, url, json=None, timeout=None):
        method = url.rsplit("/", 1)[-1]
        self.sent.append((method, json))
        res = self.updates if method == "getUpdates" else {}
        self.updates = [] if method == "getUpdates" else self.updates

        class R:
            status_code = 200

            def json(_):
                return {"ok": True, "result": res}
        return R()


def test_telegram_only_accepts_registered_chat(cfg, monkeypatch):
    cfg["notifications"]["telegram"].update(enabled=True, chat_id="111")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    fake = FakeTG([{"update_id": 1, "message": {"chat": {"id": 999}, "text": "/jeda"}},
                   {"update_id": 2, "message": {"chat": {"id": 111}, "text": "/status"}},
                   {"update_id": 3, "callback_query": {"id": "c", "data": "ok:5", "message": {"chat": {"id": 999}}}}])
    monkeypatch.setattr(notify.requests, "post", fake)
    j = Journal(cfg["paths"]["db_abs"])
    n = notify.Notifier(cfg, j)
    calls = []
    n.poll(lambda kind, val: calls.append((kind, val)) or "ok")
    assert calls == [("command", "/status")], "pesan/klik dari chat lain harus diabaikan"
    assert j.get("tg_offset") == 4


def test_telegram_dedupe_and_disabled(cfg, monkeypatch):
    j = Journal(cfg["paths"]["db_abs"])
    assert notify.Notifier(cfg, j).send("x", "risk") is False  # nonaktif -> tidak mengirim
    cfg["notifications"]["telegram"].update(enabled=True, chat_id="111")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    fake = FakeTG([])
    monkeypatch.setattr(notify.requests, "post", fake)
    n = notify.Notifier(cfg, j)
    assert n.send("kill", "risk", dedupe_key="ks-1") and not n.send("kill", "risk", dedupe_key="ks-1")


def test_tax_export_converts_to_idr(cfg, monkeypatch):
    idx = pd.date_range("2026-01-01", periods=10, freq="D", tz="UTC")
    monkeypatch.setattr(reporting, "usdidr_history", lambda cfg: pd.Series(16_000.0, index=idx))
    trades = [{"id": 1, "broker": "paper", "pair": "EURUSD", "side": "long", "units": 1000, "entry_time": "2026-01-02",
               "entry": 1.1, "exit_time": "2026-01-05T10:00:00+00:00", "exit": 1.12, "pnl": 20.0, "status": "closed"}]
    df = reporting.tax_export(trades, cfg)
    assert df["pnl_idr"].iloc[0] == pytest.approx(320_000)
    assert reporting.yearly_summary(df)["jumlah_trade"].iloc[0] == 1


def test_profiles_and_paper_reset(cfg):
    apply_profile(cfg, "konservatif")
    assert cfg["risk"]["risk_per_trade"] == 0.0025 and cfg["risk_profile"] == "konservatif"
    j = Journal(cfg["paths"]["db_abs"])
    j.set("paper_balance", 123.0)
    j.record_equity(123.0, 123.0)
    cfg["paper_starting_balance"] = 5_000
    reset_paper_account(j, cfg)
    assert j.get("paper_balance") == 5_000 and j.equity_curve() == []
