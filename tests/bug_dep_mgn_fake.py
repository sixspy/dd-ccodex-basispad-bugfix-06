"""BUGFIX-06 乙红：保证金页把「单边余额涨」当成「权益已注资」的假绿。

- 入金缺权益边时，不得在保证金/权益口径上凭空出现注资；
- 已入金簿的权益必须与 sleeves.base_equity 同源，不得只靠钱包余额或页角标；
- 回滚后余额与权益双零或双回；
- 假绿跨服务安置（保证金/总览/时间线）后，禁止单点补丁救齐。
"""
from __future__ import annotations

import pytest

WALLET_ID = 1
SLEEVE_ID = 1


def _get(client, headers, path):
    r = client.get(path, headers=headers)
    assert r.status_code == 200, (path, r.text)
    return r.json()


def _wallet_balance(client, headers, wallet_id=WALLET_ID):
    return next(w["balance"] for w in _get(client, headers, "/api/wallets") if w["id"] == wallet_id)


def _sleeve_equity(client, headers, sleeve_id=SLEEVE_ID):
    return next(s["base_equity"] for s in _get(client, headers, "/api/sleeves") if s["id"] == sleeve_id)


def _margin_state(client, headers, sleeve_id=SLEEVE_ID):
    return next(s for s in _get(client, headers, "/api/margin/states") if s["sleeve_id"] == sleeve_id)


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


def test_margin_equity_follows_sleeve_equity_after_deposit(app_env, auth):
    """入金后重算保证金：权益增量必须与策略簿权益增量一致（同源），不能把单边钱包涨当注资。"""
    # 先重算一次把保证金口径与策略簿对齐，并以之为基线
    assert app_env.post(f"/api/margin/recompute/{SLEEVE_ID}", headers=auth).status_code == 200
    e0 = _sleeve_equity(app_env, auth)
    m0 = _margin_state(app_env, auth)["equity"]
    # 保证金权益 = base_equity + 仓位项；锚在权益而非钱包，记录仓位项偏移
    offset0 = m0 - e0

    r = _deposit(app_env, auth, "WTX-RED-B-001", 5000.0)
    assert r.status_code == 200, r.text

    e1 = _sleeve_equity(app_env, auth)
    assert e1 == pytest.approx(e0 + 5000.0), "入金必须同事务加计策略簿权益"

    rr = app_env.post(f"/api/margin/recompute/{SLEEVE_ID}", headers=auth)
    assert rr.status_code == 200, rr.text
    m1 = _margin_state(app_env, auth)["equity"]
    # 保证金权益增量须与策略簿权益增量一致（同源），非单边钱包涨
    assert m1 - m0 == pytest.approx(e1 - e0), (
        f"保证金权益增量 {m1 - m0} != 策略簿权益增量 {e1 - e0}（单边余额涨被当成注资假绿）"
    )
    assert m1 - e1 == pytest.approx(offset0), "保证金权益锚必须仍是策略簿权益"


def test_rejected_deposit_leaves_margin_equity_untouched(app_env, auth):
    """缺权益边整笔回滚后：余额与权益双零改；保证金重算不得假绿。"""
    assert app_env.post(f"/api/margin/recompute/{SLEEVE_ID}", headers=auth).status_code == 200
    w0 = _wallet_balance(app_env, auth)
    e0 = _sleeve_equity(app_env, auth)
    m0 = _margin_state(app_env, auth)["equity"]

    r = _deposit(app_env, auth, "WTX-RED-B-002", 8888.0, sleeve_id=None)
    assert r.status_code in (400, 409, 422), r.text

    assert _wallet_balance(app_env, auth) == pytest.approx(w0)
    assert _sleeve_equity(app_env, auth) == pytest.approx(e0)

    rr = app_env.post(f"/api/margin/recompute/{SLEEVE_ID}", headers=auth)
    assert rr.status_code == 200, rr.text
    assert _margin_state(app_env, auth)["equity"] == pytest.approx(m0)


def test_dashboard_wallet_sum_does_not_fake_sleeve_equity(app_env, auth):
    """总览页不得只靠钱包余额合计显示"已注资"；被拒入金后钱包合计须原值。"""
    s0 = _get(app_env, auth, "/api/dashboard/summary")
    r = _deposit(app_env, auth, "WTX-RED-B-003", 4321.0, sleeve_id=None)
    assert r.status_code in (400, 409, 422), r.text
    s1 = _get(app_env, auth, "/api/dashboard/summary")
    assert s1["wallet_balance_sum"] == pytest.approx(s0["wallet_balance_sum"])


def test_timeline_shows_posted_deposit_only_when_equity_posted(app_env, auth):
    """时间线纳入入金流水：正式入金必现，含权益边的被拒入金必不现（不得只显流水、权益缺席）。"""
    e0 = _sleeve_equity(app_env, auth)
    r = _deposit(app_env, auth, "WTX-RED-B-004", 2500.0)
    assert r.status_code == 200, r.text
    assert _sleeve_equity(app_env, auth) == pytest.approx(e0 + 2500.0)

    tx = next(t for t in _get(app_env, auth, "/api/wallets/txs") if t["code"] == "WTX-RED-B-004")
    assert tx["status"] == "posted"

    events = _get(app_env, auth, "/api/history/timeline")
    deps = [e for e in events if e.get("code") == "WTX-RED-B-004"]
    assert len(deps) == 1, "正式入金流水必须在时间线上可见"
    assert deps[0]["status"] == "posted"
    assert deps[0]["kind"] == "wallet_tx"

    # 被拒入金不得出现在时间线
    r2 = _deposit(app_env, auth, "WTX-RED-B-005", 999.0, sleeve_id=None)
    assert r2.status_code in (400, 409, 422), r2.text
    codes = {e.get("code") for e in _get(app_env, auth, "/api/history/timeline")}
    assert "WTX-RED-B-005" not in codes
