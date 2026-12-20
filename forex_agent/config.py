"""Konfigurasi: nilai default yang aman + override dari config.yaml dan variabel lingkungan."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    # paper = simulasi lokal (default, aman) | oanda | mt5
    "broker": "paper",
    # auto = eksekusi otomatis | approval = sinyal menunggu persetujuan Anda di UI
    "mode": "approval",
    "account_currency": "USD",
    "paper_starting_balance": 10_000.0,
    "universe": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"],
    "timeframe": "D1",  # strategi swing berbasis bar harian
    "loop_interval_minutes": 60,
    "research": {
        "refresh_days": 7,            # riset ulang (walk-forward) tiap N hari
        "history_years": 15,
        "train_years": 4,
        "test_years": 1,
        "min_oos_trades": 15,
        "min_oos_profit_factor": 1.10,   # PF OOS >= 1,10 dan SQN >= 1 -> "approved" (risiko penuh)
        "min_oos_sqn": 1.0,              # SQN = rata2 R / std R x sqrt(n) ~ statistik-t sederhana
        "watch_oos_profit_factor": 1.00, # ekspektasi OOS positif tapi bukti lemah -> "watch" (risiko 50%)
        "use_calendar": True,
        "use_cot": True,
        "use_rates": True,
        "use_news": True,
        "use_ai_brief": True,          # hanya aktif bila ANTHROPIC_API_KEY tersedia
        "ai_model": "claude-opus-5-5",
    },
    "strategy": {
        "trend_ema": 200,
        "fast_ema": 50,
        "mom_short": 63,     # ~3 bulan
        "mom_mid": 126,      # ~6 bulan
        "mom_long": 252,     # ~12 bulan
        "vol_ratio_halve": 2.0,  # ATR20/ATR100 > 2 -> ukuran posisi 50%
        "atr_period": 20,
        "min_trend_score": 0.5,
        "max_atr_percentile": 0.95,
        # grid kecil untuk walk-forward (sengaja kecil agar tidak overfitting)
        "grid": {
            "entry_lookback": [20, 55],
            "exit_lookback": [10, 20],
            "stop_atr": [2.0, 3.0],
        },
        "default_params": {"entry_lookback": 55, "exit_lookback": 20, "stop_atr": 3.0},
        "take_profit_r": 0,   # 0 = tanpa TP tetap; keluar via trailing stop / channel (gaya trend-following)
    },
    "risk": {
        "risk_per_trade": 0.005,       # 0,5% ekuitas per posisi
        "max_open_positions": 4,
        "max_positions_per_currency": 3,   # 3 x 0,5% = maks 1,5% risiko searah pada 1 mata uang (mis. USD)
        "max_total_risk": 0.03,        # total risiko terbuka maks 3%
        "daily_loss_limit": 0.02,      # stop entry baru bila rugi harian > 2%
        "drawdown_reduce": 0.10,       # drawdown > 10% dari puncak -> risiko per posisi dipotong 50%
        "max_drawdown": 0.20,          # kill-switch: drawdown > 20% -> berhenti, validasi ulang
        "max_leverage": 3.0,           # batas total notional / ekuitas
        "news_blackout_hours": 6,      # tidak buka posisi baru dekat rilis berdampak tinggi
        "no_friday_entry_after_utc": 18,  # tidak buka posisi Jumat setelah 18:00 UTC (risiko gap akhir pekan)
        "max_adverse_carry": 0.02,     # tolak entry yg membayar swap > 2%/thn kecuali skor tren = ±1
        "max_spread_pips": 3.0,
        "min_units": 1000,             # lot minimum broker (0,01 lot)
        "lot_step_units": 1000,        # kelipatan lot (0,01 lot)
    },
    "costs": {  # asumsi biaya untuk backtest & paper (pip)
        "spread_pips": {"default": 1.5, "EURUSD": 1.0, "USDJPY": 1.2, "GBPUSD": 1.5,
                         "AUDUSD": 1.3, "USDCAD": 1.8, "USDCHF": 1.8, "NZDUSD": 2.0},
        "slippage_pips": 0.3,
        "swap_markup_annual": 0.01,  # markup swap broker (1%/thn dari notional) di atas selisih suku bunga
    },
    # Notifikasi & persetujuan dari HP (token bot di .env: TELEGRAM_BOT_TOKEN)
    "notifications": {"telegram": {"enabled": False, "chat_id": "", "token_env": "TELEGRAM_BOT_TOKEN",
                                   "events": ["signal", "trade", "risk", "daily", "error"]}},
    # Gerbang kelulusan Paper -> Demo -> Live
    "graduation": {"min_days_paper": 90, "min_days_demo": 60, "min_trades": 10},
    "compliance": {"broker_confirmed_bot": False},  # centang hanya bila ada konfirmasi TERTULIS broker
    "risk_profile": "standar",
    # Pelacak prospektif carry (portofolio bayangan, tanpa order sungguhan)
    "carry_tracker": {
        "enabled": True,
        # Isi dengan swap broker Anda (%/thn atas notional, + = diterima) bila broker tidak bisa dibaca otomatis:
        # "swap_overrides": {"AUDUSD": {"long": 0.2, "short": -2.1}},
        "swap_overrides": {},
    },
    "oanda": {"environment": "practice", "account_id": "", "token_env": "OANDA_API_TOKEN"},
    # standard: 0,01 lot = 1.000 unit | cent: 0,01 lot = 10 unit riil (akun cent, umumnya broker offshore)
    "account_type": "standard",
    "mt5": {"login": 0, "server": "", "password_env": "MT5_PASSWORD", "path": "", "magic": 260419,
            "symbol_suffix": "", "account_type": "auto"},
    "paths": {"data_dir": "data", "db": "data/agent.db"},
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_dotenv(path: Path | None = None) -> None:
    """Pembaca .env minimalis (KEY=VALUE) tanpa dependensi tambahan."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    load_dotenv()
    path = Path(path) if path else ROOT / "config.yaml"
    user = {}
    if path.exists():
        user = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg = _deep_merge(DEFAULTS, user)
    if cfg.get("account_type") == "cent":
        user_risk = user.get("risk") or {}
        cfg["risk"].setdefault("min_units", 10)
        if "min_units" not in user_risk:
            cfg["risk"]["min_units"] = 10
        if "lot_step_units" not in user_risk:
            cfg["risk"]["lot_step_units"] = 10
        if (user.get("mt5") or {}).get("account_type") in (None, "auto"):
            cfg["mt5"]["account_type"] = "cent"
    data_dir = ROOT / cfg["paths"]["data_dir"]
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg["paths"]["data_dir_abs"] = str(data_dir)
    cfg["paths"]["db_abs"] = str(ROOT / cfg["paths"]["db"])
    return cfg


def save_config(cfg: dict[str, Any], path: str | Path | None = None) -> None:
    path = Path(path) if path else ROOT / "config.yaml"
    clean = copy.deepcopy(cfg)
    clean["paths"].pop("data_dir_abs", None)
    clean["paths"].pop("db_abs", None)
    path.write_text(yaml.safe_dump(clean, sort_keys=False, allow_unicode=True), encoding="utf-8")


# ---- Metadata instrumen -------------------------------------------------

def split_pair(pair: str) -> tuple[str, str]:
    pair = pair.replace("_", "").replace("/", "").upper()
    return pair[:3], pair[3:6]


def pip_size(pair: str) -> float:
    _, quote = split_pair(pair)
    return 0.01 if quote == "JPY" else 0.0001


def spread_pips(cfg: dict, pair: str) -> float:
    sp = cfg["costs"]["spread_pips"]
    return float(sp.get(pair, sp.get("default", 1.5)))


# ---- Preset profil risiko (dipilih di UI). "kustom" = nilai risk.* apa adanya.
RISK_PROFILES: dict[str, dict] = {
    "konservatif": {"label": "Konservatif — untuk modal yang tidak boleh turun banyak",
                    "risk": {"risk_per_trade": 0.0025, "max_open_positions": 3, "max_total_risk": 0.015,
                             "daily_loss_limit": 0.01, "drawdown_reduce": 0.06, "max_drawdown": 0.12,
                             "max_leverage": 2.0}},
    "standar": {"label": "Standar (disarankan) — sesuai riset: 0,5% per posisi",
                "risk": {"risk_per_trade": 0.005, "max_open_positions": 4, "max_total_risk": 0.03,
                         "daily_loss_limit": 0.02, "drawdown_reduce": 0.10, "max_drawdown": 0.20,
                         "max_leverage": 3.0}},
}


def apply_profile(cfg: dict, name: str) -> dict:
    if name in RISK_PROFILES:
        cfg["risk"].update(RISK_PROFILES[name]["risk"])
    cfg["risk_profile"] = name
    return cfg
