"""BUGFIX-06 甲红：入金流水正式在而权益正式未加（缺权益边）。

正确性口径：甲路径（整笔回滚）。
- deposit 必须同事务双写 wallets.balance 与 sleeves.base_equity；
- 缺权益边（无 sleeve_id / sleeve 不存在）整笔回滚，wallet_txs 正式零增，
  余额与权益双零改；
- 拒绝/回滚须留痕，交班点名入金单与缺边字段。
"""
from __future__ import annotations

import pytest

WALLET_ID = 1
SLEEVE_ID = 1


def _wallets(client, headers):
    r = client.get("/api/wallets", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _wallet_balance(client, headers, wallet_id=WALLET_ID):
    return next(w["balance"] for w in _wallets(client, headers) if w["id"] == wallet_id)


def _sleeves(client, headers):
    r = client.get("/api/sleeves", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _sleeve_equity(client, headers, sleeve_id=SLEEVE_ID):
    return next(s["base_equity"] for s in _sleeves(client, headers) if s["id"] == sleeve_id)


def _txs(client, headers):
    r = client.get("/api/wallets/txs", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _audit(client, headers):
    r = client.get("/api/audit?limit=500", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _deposit(client, headers, code, amount, sleeve_id=SLEEVE_ID):
    return client.post(
        "/api/wallets/txs",
        headers=headers,
        json={
            "code": code,
            "wallet_id": WALLET_ID,
            "kind": "deposit",
            "amount": amount,
            "sleeve_id": sleeve_id,
            "tx_hash": "paper-" + code,
        },
    )


def test_deposit_posts_wallet_and_sleeve_same_tx(app_env, auth):
    """流水正式在 → 权益也必须正式加，双边同事务。"""
    w0 = _wallet_balance(app_env, auth)
    e0 = _sleeve_equity(app_env, auth)
    rows0 = len(_txs(app_env, auth))

    r = _deposit(app_env, auth, "WTX-RED-A-001", 1234.5)
    assert r.status_code == 200, r.text
    tx = r.json()
    assert tx["status"] == "posted"
    assert tx["sleeve_id"] == SLEEVE_ID

    # 流水正式在
    assert len(_txs(app_env, auth)) == rows0 + 1
    assert any(t["code"] == "WTX-RED-A-001" and t["status"] == "posted" for t in _txs(app_env, auth))
    # 双边同事务
    assert _wallet_balance(app_env, auth) == pytest.approx(w0 + 1234.5)
    assert _sleeve_equity(app_env, auth) == pytest.approx(e0 + 1234.5)


def test_deposit_without_sleeve_rolls_back(app_env, auth):
    """deposit 必双边；缺权益边则流水整笔回滚、正式零增。"""
    w0 = _wallet_balance(app_env, auth)
    e0 = _sleeve_equity(app_env, auth)
    n0 = len(_txs(app_env, auth))

    r = _deposit(app_env, auth, "WTX-RED-A-002", 777.0, sleeve_id=None)
    assert r.status_code in (400, 409, 422), r.text

    assert _wallet_balance(app_env, auth) == pytest.approx(w0)
    assert _sleeve_equity(app_env, auth) == pytest.approx(e0)
    assert len(_txs(app_env, auth)) == n0
    assert not any(t["code"] == "WTX-RED-A-002" for t in _txs(app_env, auth))

    # 回滚留痕：点名入金单与缺边字段
    traces = [
        a for a in _audit(app_env, auth)
        if a["action"] == "deposit_eq_edge_rejected" and "WTX-RED-A-002" in a["detail"]
    ]
    assert traces, "缺权益边整笔回滚必须留可交班的审计痕"
    assert "equity" in traces[0]["detail"]


def test_deposit_unknown_sleeve_rolls_back(app_env, auth):
    """sleeve 不存在＝权益边无处落，整笔回滚，余额不得单边上涨。"""
    w0 = _wallet_balance(app_env, auth)
    e0 = _sleeve_equity(app_env, auth)
    n0 = len(_txs(app_env, auth))

    r = _deposit(app_env, auth, "WTX-RED-A-003", 321.0, sleeve_id=99999)
    assert r.status_code in (400, 404, 409, 422), r.text

    assert _wallet_balance(app_env, auth) == pytest.approx(w0)
    assert _sleeve_equity(app_env, auth) == pytest.approx(e0)
    assert len(_txs(app_env, auth)) == n0
    assert not any(t["code"] == "WTX-RED-A-003" for t in _txs(app_env, auth))
