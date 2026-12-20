import pytest

from forex_agent.brokers.mt5 import MT5Broker, diagnose
from forex_agent.config import DEFAULTS, _deep_merge
from forex_agent.journal import Journal, now_iso
from tests.fake_mt5 import FakeMT5


@pytest.fixture
def mcfg(cfg):
    cfg["broker"] = "mt5"
    cfg["universe"] = ["EURUSD", "USDJPY", "USDCAD"]
    return cfg


def test_auto_suffix_and_position_id_mapping(mcfg):
    fake = FakeMT5(suffix=".m")
    b = MT5Broker(mcfg, fake)
    assert b.sym("EURUSD") == "EURUSD.m"
    res = b.place_market_order("EURUSD", "long", 10_000, stop=1.09)
    pos = b.get_positions()
    assert len(pos) == 1 and res["id"] == pos[0]["id"], "ID posisi harus tiket posisi, bukan tiket order"
    assert res["lots"] == 0.1 and pos[0]["pair"] == "EURUSD" and pos[0]["units"] == 10_000


def test_closed_pnl_includes_swap_and_commission(mcfg):
    fake = FakeMT5(suffix="")
    b = MT5Broker(mcfg, fake)
    res = b.place_market_order("EURUSD", "long", 10_000, stop=1.0900)
    fake.broker_stop_out(int(res["id"]), swap=-2.0)
    info = b.closed_position_info(res["id"])
    price_loss = (1.0900 - 1.10005) * 10_000
    assert info["reason"] == "stop-loss"
    commission = 2 * (-3.5 * 0.1 * 100)  # komisi masuk + keluar di simulator
    assert info["pnl"] == pytest.approx(price_loss - 2.0 + commission)  # profit + swap + komisi
    assert info["commission"] < 0 and info["swap"] == -2.0


def test_cent_account_converts_to_usd(mcfg):
    fake = FakeMT5(currency="USC", balance=100_000.0, suffix="c")  # 100.000 sen = USD 1.000
    b = MT5Broker(mcfg, fake)
    assert b.cent and b.get_account() == {"balance": 1000.0, "equity": 1000.0, "currency": "USD"}
    res = b.place_market_order("EURUSD", "long", 10, stop=1.09)  # 10 unit riil = 0,01 lot cent
    assert res["lots"] == 0.01


def test_autotrading_disabled_has_clear_message(mcfg):
    b = MT5Broker(mcfg, FakeMT5(trade_allowed=False))
    with pytest.raises(RuntimeError, match="Algo Trading"):
        b.place_market_order("EURUSD", "long", 10_000, stop=1.09)


def test_diagnose_reports_currency_mismatch_and_symbols(mcfg):
    mcfg["account_currency"] = "IDR"
    res = diagnose(mcfg, FakeMT5(suffix=".m"))
    msgs = " ".join(m for _, m in res)
    assert any(st == "fail" and "Mata uang akun" in m for st, m in res)
    assert "EURUSD → simbol 'EURUSD.m'" in msgs and "Akhiran simbol terdeteksi" in msgs


def test_cent_config_sets_min_units(tmp_path, monkeypatch):
    from forex_agent import config as C
    p = tmp_path / "c.yaml"
    p.write_text("account_type: cent\n")
    monkeypatch.setattr(C, "ROOT", tmp_path)
    cfg = C.load_config(p)
    assert cfg["risk"]["min_units"] == 10 and cfg["mt5"]["account_type"] == "cent"


def test_agent_records_broker_side_stop_with_full_pnl(mcfg):
    from forex_agent.agent import ForexAgent
    a = ForexAgent(mcfg)
    fake = FakeMT5(suffix="")
    a._broker = MT5Broker(mcfg, fake)
    res = a.broker.place_market_order("EURUSD", "long", 10_000, stop=1.0900)
    a.j.open_trade(broker="mt5", broker_id=res["id"], pair="EURUSD", side="long", units=10_000,
                   entry_time=now_iso(), entry=res["fill_price"], stop=1.09, status="open", risk_amount=100.5)
    a._sync_closed([])
    assert a.j.trades()[0]["status"] == "open", "posisi yang masih terbuka tidak boleh ditandai tertutup"
    fake.broker_stop_out(int(res["id"]))
    a._sync_closed([])
    t = a.j.trades()[0]
    assert t["status"] == "closed" and t["pnl"] < -100 and t["note"] == "stop-loss"
