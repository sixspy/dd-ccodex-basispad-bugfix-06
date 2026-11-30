"""BUGFIX-06 并发对打入口：duel_dep_skip_eq_pack。

对打两路「入金权益边互斥」：
- 路 A / 路 B 同时向同一 (钱包, 策略簿) 权益边提交 deposit；
- 正确性口径（甲路径）：先到者正式双写（流水 + 权益同事务），后到者零正式、仅留痕；
- 断言：正式入金恰好 1 条，余额与权益各只加一次；双成即判失败（互斥键失效）。

用法：
    python scripts/duel_dep_skip_eq_pack.py
退出码 0=通过，1=争用双成或半边（半写）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _state(client, headers):
    wallets = {w["id"]: w["balance"] for w in client.get("/api/wallets", headers=headers).json()}
    sleeves = {s["id"]: s["base_equity"] for s in client.get("/api/sleeves", headers=headers).json()}
    txs = client.get("/api/wallets/txs", headers=headers).json()
    return wallets, sleeves, txs


def run_duel(amount: float = 1000.0) -> int:
    dbmod.DB_PATH = Path(tempfile.mkdtemp(prefix="duel_dep_")) / "duel.db"
    dbmod.init_db()
    from fastapi.testclient import TestClient
    from app import app

    with TestClient(app) as client:
        headers = _login(client, "trader", "trader123")
        w0, s0, t0 = _state(client, headers)
        wallet_id, sleeve_id = 1, 1
        n0 = len(t0)
        # 同一条入金指令由两路网关并发送达（客户端重试 / 双路入口）。
        code = "DUEL-SAME-1"

        barrier = threading.Barrier(2)
        results: list = []

        def worker(route):
            barrier.wait(timeout=10)
            r = client.post(
                "/api/wallets/txs",
                headers=headers,
                json={
                    "code": code,
                    "wallet_id": wallet_id,
                    "kind": "deposit",
                    "amount": amount,
                    "sleeve_id": sleeve_id,
                    "tx_hash": "duel-" + route,
                },
            )
            results.append((route, r.status_code))

        threads = [
            threading.Thread(target=worker, args=("A",)),
            threading.Thread(target=worker, args=("B",)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        w1, s1, t1 = _state(client, headers)
        ok = [c for c, s in results if s == 200]
        rejected = [c for c, s in results if s != 200]
        posted = [x for x in t1 if x["code"] == code and x["status"] == "posted"]
        dw = w1[wallet_id] - w0[wallet_id]
        de = s1[sleeve_id] - s0[sleeve_id]
        added_txs = len(t1) - n0

        print(f"对打结果: {results}")
        print(f"正式流水新增={added_txs} 余额增量={dw} 权益增量={de}")

        verdict = 0
        if len(ok) != 1 or len(rejected) != 1:
            print("FAIL: 互斥失效，两路入金无锁双成")
            verdict = 1
        if len(posted) != 1 or added_txs != 1:
            print("FAIL: 正式入金条数不为 1（后到者未零正式）")
            verdict = 1
        if abs(dw - amount) > 1e-6 or abs(de - amount) > 1e-6:
            print("FAIL: 余额/权益未各加一次（半边或半写）")
            verdict = 1

        # 互斥败方仅痕：被拒单必须留审计痕，且无正式流水
        rejects = client.get("/api/audit/deposit_equity_rejects", headers=headers).json()
        if not any(code in (a["entity_id"], a["detail"]) for a in rejects):
            print("FAIL: 互斥败方缺交班痕迹")
            verdict = 1

        print("PASS: 入金权益边互斥成立（先到者正式双写，后到者零正式仅痕）"
              if verdict == 0 else "FAIL: duel_dep_skip_eq_pack 未通过")
        return verdict


if __name__ == "__main__":
    raise SystemExit(run_duel())
