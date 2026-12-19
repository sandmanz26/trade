"""CLI: python -m forex_agent <perintah>

  research            Jalankan riset sekarang (walk-forward, suku bunga, COT, kalender, berita)
  backtest PAIR       Backtest walk-forward satu pair, tampilkan ringkasan
  run                 Jalankan agen terus-menerus (loop)
  once                Jalankan satu siklus agen
  status              Ringkasan akun, posisi, sinyal tertunda
  approve ID | reject ID   Setujui/tolak sinyal (mode approval)
  pause | resume      Jeda/lanjutkan agen
  close-all           Tutup semua posisi milik agen
  carry               Perbarui & tampilkan pelacak prospektif carry (portofolio bayangan)
  carry-reset         Hapus riwayat pelacak carry dan mulai ulang dari hari ini
"""
from __future__ import annotations

import json
import sys

from .agent import ForexAgent
from .config import load_config


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    cfg = load_config()
    if cmd == "backtest":
        from .backtest import walk_forward
        from .data import get_history
        from .research import carry_series, fetch_rate_history
        pair = (args[0] if args else "EURUSD").upper()
        wf = walk_forward(pair, get_history(pair, cfg), cfg, carry_series(pair, fetch_rate_history(cfg)))
        print(json.dumps({"pair": pair, "oos": wf["oos_metrics"], "baseline_default_params": wf["baseline_metrics"],
                          "final_params": wf["final_params"], "n_trials": wf["n_trials"]}, indent=2, default=str))
        return 0
    agent = ForexAgent(cfg)
    if cmd == "research":
        rep = agent.research(force=True)
        for p, d in rep["pairs"].items():
            o = d.get("oos", {})
            print(f"{p:8s} {d['status']:9s} OOS trades={o.get('trades', 0):3d} PF={o.get('profit_factor', 0):.2f} "
                  f"ret={o.get('total_return', 0):+.2%} maxDD={o.get('max_drawdown', 0):.2%}")
        print("Portofolio OOS:", rep.get("portfolio_oos"))
        for n in rep.get("notes", []):
            print("CATATAN:", n)
    elif cmd == "run":
        agent.run_forever()
    elif cmd == "once":
        print(json.dumps(agent.cycle(), indent=2, default=str))
    elif cmd == "status":
        print(json.dumps({"account": agent.broker.get_account(), "positions": agent.broker.get_positions(),
                          "pending": agent.j.signals(status="pending")}, indent=2, default=str))
    elif cmd == "approve":
        print(agent.execute(int(args[0])))
    elif cmd == "reject":
        agent.reject(int(args[0]))
    elif cmd == "pause":
        agent.j.set("paused", True)
        print("Agen dijeda.")
    elif cmd == "resume":
        agent.j.set("paused", False)
        print("Agen dilanjutkan.")
    elif cmd == "close-all":
        agent.close_all()
    elif cmd in ("carry", "carry-reset"):
        from .carry_tracker import CarryTracker
        src = None if cfg.get("broker", "paper") == "paper" else agent.broker
        tr = CarryTracker(cfg, agent.j, src)
        if cmd == "carry-reset":
            tr.reset()
        st = tr.update()
        print(json.dumps({"state": st, "evaluation": tr.evaluation()}, indent=2, default=str))
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
