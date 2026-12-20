"""Simulator minimal paket MetaTrader5 untuk pengujian di luar Windows."""
from __future__ import annotations

from types import SimpleNamespace as NS


class FakeMT5:
    TRADE_ACTION_DEAL, TRADE_ACTION_SLTP = 1, 6
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    ORDER_TIME_GTC = 0
    TRADE_RETCODE_DONE = 10009
    TIMEFRAME_D1 = 16408

    def __init__(self, currency="USD", balance=10_000.0, suffix=".m", trade_allowed=True, contract=100_000):
        self.acct = NS(login=123, server="Broker-Demo", company="Broker Uji", trade_mode=0, currency=currency,
                       leverage=100, balance=balance, equity=balance, trade_expert=True)
        self.term = NS(build=5000, connected=True, trade_allowed=trade_allowed)
        self.prices = {"EURUSD": 1.1000, "USDJPY": 150.00, "USDCAD": 1.4400}
        self.suffix, self.contract = suffix, contract
        self.positions, self.deals = [], []
        self._ticket = 1000

    # --- dasar
    def initialize(self, **kw):
        return True

    def last_error(self):
        return (1, "Success")

    def account_info(self):
        return self.acct

    def terminal_info(self):
        return self.term

    def _base(self, name):
        return name[:6] if name[:6] in self.prices and name == name[:6] + self.suffix else None

    def symbols_get(self, pattern=""):
        key = pattern.strip("*")
        return [NS(name=p + self.suffix) for p in self.prices if key in p]

    def symbol_info(self, name):
        b = self._base(name)
        if not b:
            return None
        jpy = b.endswith("JPY")
        return NS(name=name, point=0.001 if jpy else 0.00001, digits=3 if jpy else 5,
                  trade_contract_size=self.contract, volume_min=0.01, volume_step=0.01, volume_max=100,
                  filling_mode=2, swap_mode=1, swap_long=-5.0, swap_short=1.0, trade_mode=4)

    def symbol_info_tick(self, name):
        px = self.prices[self._base(name)]
        sp = 0.01 if name.startswith("USDJPY") else 0.0001
        return NS(bid=px - sp / 2, ask=px + sp / 2)

    def symbol_select(self, name, enable):
        return self._base(name) is not None

    def positions_get(self, ticket=None, symbol=None):
        ps = self.positions
        if ticket is not None:
            ps = [p for p in ps if p.ticket == ticket]
        if symbol is not None:
            ps = [p for p in ps if p.symbol == symbol]
        return tuple(ps)

    def order_check(self, req):
        return NS(retcode=0, comment="Done")

    # --- eksekusi
    def _profit(self, p, price):
        d = 1 if p.type == 0 else -1
        raw = d * (price - p.price_open) * p.volume * self.contract
        return raw / price if p.symbol.startswith("USD") else raw  # akun USD

    def order_send(self, req):
        if not self.term.trade_allowed:
            return NS(retcode=10027, comment="AutoTrading disabled by client", order=0, price=0)
        if req["action"] == self.TRADE_ACTION_SLTP:
            p = self.positions_get(ticket=req["position"])[0]
            p.sl = req["sl"]
            return NS(retcode=self.TRADE_RETCODE_DONE, order=0, price=0)
        if "position" in req:  # tutup
            p = self.positions_get(ticket=req["position"])[0]
            return self._close(p, req["price"], reason=3)
        self._ticket += 1
        order = self._ticket
        self._ticket += 1
        pos = NS(ticket=self._ticket, identifier=order, symbol=req["symbol"], type=req["type"],
                 volume=req["volume"], price_open=req["price"], sl=req.get("sl", 0), tp=req.get("tp", 0),
                 profit=0.0, swap=0.0, magic=req["magic"], time=1_700_000_000)
        self.positions.append(pos)
        self.deals.append(NS(position_id=pos.ticket, entry=0, price=req["price"], profit=0.0, swap=0.0,
                             commission=-3.5 * req["volume"] * 100, fee=0.0, reason=3, time=1_700_000_000))
        return NS(retcode=self.TRADE_RETCODE_DONE, order=order, price=req["price"], comment="Done")

    def _close(self, p, price, reason, swap=0.0):
        self.positions.remove(p)
        self.deals.append(NS(position_id=p.ticket, entry=1, price=price, profit=self._profit(p, price), swap=swap,
                             commission=-3.5 * p.volume * 100, fee=0.0, reason=reason, time=1_700_100_000))
        return NS(retcode=self.TRADE_RETCODE_DONE, order=0, price=price, comment="Done")

    def broker_stop_out(self, ticket, swap=-2.0):
        """Simulasi stop-loss tersentuh di server broker (bukan oleh agen)."""
        p = self.positions_get(ticket=ticket)[0]
        self._close(p, p.sl, reason=4, swap=swap)

    def history_deals_get(self, position=None):
        return tuple(d for d in self.deals if d.position_id == position)
