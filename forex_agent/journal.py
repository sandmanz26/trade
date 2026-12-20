"""Jurnal & status agen di SQLite — dipakai bersama oleh agen dan antarmuka web."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, pair TEXT, action TEXT, price REAL, stop REAL,
  units REAL, risk_amount REAL, confidence REAL, status TEXT, reasons TEXT, decision TEXT, params TEXT);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT, broker_id TEXT, pair TEXT, side TEXT, units REAL,
  entry_time TEXT, entry REAL, stop REAL, tp REAL, exit_time TEXT, exit REAL, pnl REAL, status TEXT,
  risk_amount REAL, notional REAL, params TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS equity (ts TEXT, equity REAL, balance REAL);
CREATE TABLE IF NOT EXISTS logs (ts TEXT, level TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS research (ts TEXT, report TEXT);
CREATE TABLE IF NOT EXISTS paper_positions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pair TEXT, side TEXT, units REAL, entry REAL, stop REAL,
  tp REAL, open_time TEXT, last_check TEXT, comment TEXT);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Journal:
    _lock = threading.Lock()

    def __init__(self, db_path: str):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.path = db_path
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def execute(self, sql: str, args: tuple = ()) -> int:
        with self._lock, self._conn() as c:
            cur = c.execute(sql, args)
            return cur.lastrowid

    def query(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    # --- state ---
    def get(self, key: str, default=None):
        rows = self.query("SELECT value FROM state WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set(self, key: str, value) -> None:
        self.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, default=str)))

    # --- log ---
    def log(self, message: str, level: str = "INFO") -> None:
        self.execute("INSERT INTO logs VALUES(?,?,?)", (now_iso(), level, message))

    def logs(self, limit: int = 200) -> list[dict]:
        return self.query("SELECT * FROM logs ORDER BY rowid DESC LIMIT ?", (limit,))

    # --- signals ---
    def add_signal(self, sig: dict, status: str, decision: list[str], units: float = 0, risk_amount: float = 0) -> int:
        return self.execute(
            "INSERT INTO signals(ts,pair,action,price,stop,units,risk_amount,confidence,status,reasons,decision,params)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (now_iso(), sig["pair"], sig["action"], sig["price"], sig.get("stop"), units, risk_amount,
             sig.get("confidence", 0), status, json.dumps(sig.get("reasons", [])), json.dumps(decision),
             json.dumps(sig.get("params", {}))))

    def set_signal_status(self, sid: int, status: str) -> None:
        self.execute("UPDATE signals SET status=? WHERE id=?", (status, sid))

    def signals(self, status: str | None = None, limit: int = 200) -> list[dict]:
        if status:
            return self.query("SELECT * FROM signals WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
        return self.query("SELECT * FROM signals ORDER BY id DESC LIMIT ?", (limit,))

    # --- trades ---
    def open_trade(self, **kw) -> int:
        cols = ",".join(kw.keys())
        q = ",".join("?" for _ in kw)
        return self.execute(f"INSERT INTO trades({cols}) VALUES({q})", tuple(kw.values()))

    def update_trade(self, tid: int, **kw) -> None:
        sets = ",".join(f"{k}=?" for k in kw)
        self.execute(f"UPDATE trades SET {sets} WHERE id=?", (*kw.values(), tid))

    def trades(self, status: str | None = None, limit: int = 500) -> list[dict]:
        if status:
            return self.query("SELECT * FROM trades WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
        return self.query("SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,))

    # --- equity ---
    def record_equity(self, equity: float, balance: float) -> None:
        self.execute("INSERT INTO equity VALUES(?,?,?)", (now_iso(), equity, balance))

    def equity_curve(self) -> list[dict]:
        return self.query("SELECT * FROM equity ORDER BY ts")

    # --- research ---
    def save_research(self, report: dict) -> None:
        self.execute("INSERT INTO research VALUES(?,?)", (now_iso(), json.dumps(report, default=str)))

    def latest_research(self) -> dict | None:
        rows = self.query("SELECT * FROM research ORDER BY rowid DESC LIMIT 1")
        if not rows:
            return None
        rep = json.loads(rows[0]["report"])
        rep["_ts"] = rows[0]["ts"]
        return rep


def reset_paper_account(journal: "Journal", cfg: dict) -> None:
    """Reset akun simulasi: posisi, saldo, riwayat ekuitas, trade & sinyal paper."""
    journal.execute("DELETE FROM paper_positions")
    journal.execute("DELETE FROM equity")
    journal.execute("DELETE FROM trades WHERE broker='paper'")
    journal.execute("DELETE FROM signals")
    for k in ("peak_equity", "day_start_equity", "day", "stage_start_paper", "kill_switch_hits_paper"):
        journal.execute("DELETE FROM state WHERE key=?", (k,))
    journal.execute("DELETE FROM state WHERE key LIKE 'last_bar_%'")
    journal.set("paper_balance", float(cfg["paper_starting_balance"]))
    journal.log(f"Akun simulasi di-reset ke {cfg['paper_starting_balance']:,.2f}.", "WARN")
