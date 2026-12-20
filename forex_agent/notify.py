"""Notifikasi & persetujuan lewat Telegram.

Mengapa: mode persetujuan manual hanya berguna jika Anda tahu ada sinyal. Sinyal kedaluwarsa
dalam ~20 jam, jadi notifikasi ke HP + tombol Setujui/Tolak adalah fitur inti, bukan kosmetik.

Keamanan:
  * Token bot hanya dari variabel lingkungan TELEGRAM_BOT_TOKEN (file .env), tidak pernah di config.
  * Perintah hanya diterima dari chat_id yang terdaftar; pesan dari chat lain diabaikan.
  * Kegagalan Telegram tidak pernah menghentikan agen.

Penyiapan: buat bot lewat @BotFather -> salin token ke .env; kirim pesan apa saja ke bot Anda,
lalu jalankan `python -m forex_agent telegram-setup` untuk mengetahui chat_id Anda.
"""
from __future__ import annotations

import os
import time

import requests

API = "https://api.telegram.org/bot{token}/{method}"

HELP = ("Perintah:\n/status — ringkasan akun & posisi\n/hari_ini — ringkasan hari ini\n"
        "/sinyal — sinyal menunggu persetujuan\n/jeda — jeda agen\n/lanjut — lanjutkan agen")


class Notifier:
    def __init__(self, cfg: dict, journal):
        tg = (cfg.get("notifications") or {}).get("telegram") or {}
        self.j = journal
        self.token = os.environ.get(tg.get("token_env", "TELEGRAM_BOT_TOKEN"), "")
        self.chat_id = str(tg.get("chat_id") or os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
        self.enabled = bool(tg.get("enabled") and self.token and self.chat_id)
        self.events = set(tg.get("events") or ["signal", "trade", "risk", "daily", "error"])

    # ------------------------------------------------------------ kirim
    def _call(self, method: str, **payload) -> dict:
        r = requests.post(API.format(token=self.token, method=method), json=payload, timeout=20)
        js = r.json()
        if not js.get("ok"):
            raise RuntimeError(js.get("description", f"HTTP {r.status_code}"))
        return js

    def send(self, text: str, event: str = "info", buttons: list[list[tuple[str, str]]] | None = None,
             dedupe_key: str | None = None) -> bool:
        if not self.enabled or (event != "info" and event not in self.events):
            return False
        if dedupe_key:
            sent = self.j.get("tg_sent_keys", [])
            if dedupe_key in sent:
                return False
            self.j.set("tg_sent_keys", (sent + [dedupe_key])[-300:])
        payload = {"chat_id": self.chat_id, "text": text[:4000], "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row]
                                                           for row in buttons]}
        try:
            self._call("sendMessage", **payload)
            return True
        except Exception as exc:  # noqa: BLE001
            self.j.log(f"Telegram gagal mengirim: {exc}", "WARN")
            return False

    # ------------------------------------------------------------ terima
    def poll(self, handler) -> int:
        """Proses pesan masuk sekali. handler(kind, value) -> teks balasan. Return jumlah update."""
        if not self.enabled:
            return 0
        offset = int(self.j.get("tg_offset", 0))
        try:
            ups = self._call("getUpdates", offset=offset, timeout=0,
                             allowed_updates=["message", "callback_query"]).get("result", [])
        except Exception as exc:  # noqa: BLE001
            self.j.log(f"Telegram gagal menerima: {exc}", "WARN")
            return 0
        for up in ups:
            self.j.set("tg_offset", up["update_id"] + 1)
            if "callback_query" in up:
                cq = up["callback_query"]
                chat = str(cq.get("message", {}).get("chat", {}).get("id", ""))
                if chat != self.chat_id:
                    continue
                reply = handler("callback", cq.get("data", ""))
                try:
                    self._call("answerCallbackQuery", callback_query_id=cq["id"], text=(reply or "OK")[:190])
                except Exception:  # noqa: BLE001
                    pass
                if reply:
                    self.send(reply)
            elif "message" in up:
                msg = up["message"]
                if str(msg.get("chat", {}).get("id", "")) != self.chat_id:
                    continue
                reply = handler("command", (msg.get("text") or "").strip())
                if reply:
                    self.send(reply)
        return len(ups)

    def discover_chat_ids(self) -> list[dict]:
        """Untuk penyiapan: chat yang baru-baru ini mengirim pesan ke bot."""
        ups = self._call("getUpdates", timeout=0).get("result", [])
        seen = {}
        for up in ups:
            chat = (up.get("message") or {}).get("chat") or {}
            if chat:
                seen[chat["id"]] = chat.get("username") or chat.get("first_name") or ""
        return [{"chat_id": k, "nama": v} for k, v in seen.items()]


def poll_forever(notifier: Notifier, handler, stop_event, interval: float = 5.0) -> None:
    while not stop_event.is_set():
        try:
            notifier.poll(handler)
        except Exception:  # noqa: BLE001
            pass
        stop_event.wait(interval)
        time.sleep(0)
