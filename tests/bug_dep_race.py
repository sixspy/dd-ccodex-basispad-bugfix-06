"""BUGFIX-06 争用红：缺陷互斥键「入金权益边互斥」下，两路入金无锁双成。

- 互斥键上后到者零正式：同一「入金权益边」资源，先到者正式双写，后到者仅留痕（409 / rejected）；
- 争用失败测：两路并发送达，不得无锁双成（余额与权益只允许被一条正式入金各加一次）；
- 互斥败方仅痕，不得半写（流水在而权益缺、或余额单边涨）。
"""
from __future__ import annotations

import threading

import pytest

WALLET_ID = 1
SLEEVE_ID = 1
RESOURCE = f"deposit_eq:{WALLET_ID}:{SLEEVE_ID}"


def _get(client, headers, path):
    r = client.get(path, headers=headers)
    assert r.status_code == 200, (path, r.text)
    return r.json()


def _wallet_balance(client, headers, wallet_id=WALLET_ID):
    return next(w["balance"] for w in _get(client, headers, "/api/wallets") if w["id"] == wallet_id)


def _sleeve_equity(client, headers, sleeve_id=SLEEVE_ID):
    return next(s["base_equity"] for s in _get(client, headers, "/api/sleeves") if s["id"] == sleeve_id)


def _txs(client, headers):
    return _get(client, headers, "/api/wallets/txs")


def _audit(client, headers):
    return _get(client, headers, "/api/audit?limit=500")


def _deposit(client, headers, code, amount):
    return client.post(
        "/api/wallets/txs",
        headers=headers,
        json={
            "code": code,
            "wallet_id": WALLET_ID,
            "kind": "deposit",
            "amount": amount,
            "sleeve_id": SLEEVE_ID,
            "tx_hash": "paper-" + code,
        },
    )


def test_deposit_equity_edge_mutex_second_loses(app_env, admin_auth, auth):
    """互斥键被占时，后到者零正式、仅留痕：不得无锁双成。"""
    # 先到者用 admin 占住互斥键（trader 也会走同一资源键）
    r0 = app_env.post(
        "/api/locks/acquire",
        headers=admin_auth,
        json={"resource": RESOURCE, "reason": "deposit_eq_edge"},
    )
    assert r0.status_code == 200, r0.text

    w0 = _wallet_balance(app_env, auth)
    e0 = _sleeve_equity(app_env, auth)
    n0 = len(_txs(app_env, auth))

    r = _deposit(app_env, auth, "WTX-RED-C-001", 1000.0)
    assert r.status_code == 409, r.text  # 后到者零正式

    # 后到者仅痕：无流水、余额与权益零改
    assert len(_txs(app_env, auth)) == n0
    assert _wallet_balance(app_env, auth) == pytest.approx(w0)
    assert _sleeve_equity(app_env, auth) == pytest.approx(e0)
    traces = [
        a for a in _audit(app_env, auth)
        if a["action"] == "deposit_eq_edge_rejected" and "WTX-RED-C-001" in a["detail"]
    ]
    assert traces, "互斥败方必须留可交班痕迹"


def test_concurrent_deposits_post_exactly_once_per_tx(app_env, auth):
    """同一条入金指令两路并发送达：后到者零正式；正式入金与余额/权益增量一一对应。"""
    w0 = _wallet_balance(app_env, auth)
    e0 = _sleeve_equity(app_env, auth)
    n0 = len(_txs(app_env, auth))

    results: list = []
    barrier = threading.Barrier(2)
    code = "WTX-RED-C-002"

    def worker(route: str):
        barrier.wait(timeout=10)
        rr = _deposit(app_env, auth, code, 1000.0)
        results.append((route, rr.status_code))

    threads = [
        threading.Thread(target=worker, args=("A",)),
        threading.Thread(target=worker, args=("B",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    ok = [c for c, s in results if s == 200]
    rejected = [c for c, s in results if s != 200]
    assert len(ok) == 1, f"争用不得无锁双成: {results}"
    assert len(rejected) == 1, f"争用败方必须零正式: {results}"

    posted = [t for t in _txs(app_env, auth) if t["code"] == code and t["status"] == "posted"]
    assert len(posted) == 1
    assert _wallet_balance(app_env, auth) == pytest.approx(w0 + 1000.0)
    assert _sleeve_equity(app_env, auth) == pytest.approx(e0 + 1000.0)
    assert len(_txs(app_env, auth)) == n0 + 1

    traces = [
        a for a in _audit(app_env, auth)
        if a["action"] == "deposit_eq_edge_rejected" and code in (a["entity_id"], a["detail"])
    ]
    assert traces, "互斥败方必须留可交班痕迹"
