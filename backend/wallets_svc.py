"""链上出入金纸面台账。"""
from __future__ import annotations

import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict
from models import WALLET_KINDS, WALLET_TX_KINDS
from policies import DEPOSIT_EQUITY_RULE, assert_writable_role

router = APIRouter(prefix="/api/wallets", tags=["wallets"])

# 入金权益边互斥键：占键仅覆盖本次过账事务；并发后到者零正式、仅留痕，顺序入金不受阻。
DEPOSIT_EQ_EDGE_TTL_SEC = 120


def deposit_eq_edge_resource(wallet_id: int, sleeve_id: int) -> str:
    """缺陷互斥键「入金权益边互斥」：同一 (钱包, 策略簿) 权益边先到者正式，后到者零正式。"""
    return f"deposit_eq:{wallet_id}:{sleeve_id}"


def _claim_deposit_eq_edge(
    conn, resource: str, holder: str, ttl_sec: int = DEPOSIT_EQ_EDGE_TTL_SEC
) -> bool:
    """原子占键：先到者 True；后到者 False（零正式，调用方只写审计痕）。"""
    now = time.time()
    conn.execute("DELETE FROM write_locks WHERE expires_at < ?", (now,))
    cur = conn.execute(
        "INSERT INTO write_locks(resource,holder,reason,expires_at) VALUES(?,?,?,?)"
        " ON CONFLICT(resource) DO NOTHING",
        (resource, holder, "deposit_eq_edge", now + ttl_sec),
    )
    return cur.rowcount > 0


def _release_deposit_eq_edge(conn, resource: str, holder: str) -> None:
    conn.execute("DELETE FROM write_locks WHERE resource=? AND holder=?", (resource, holder))


def _trace_deposit_reject(
    conn,
    actor: str,
    code: str,
    wallet_id: int,
    sleeve_id: int | None,
    missing_field: str,
    reason: str,
) -> None:
    """入金被拒的交班痕迹：点名入金单与缺边字段，口径写明整笔回滚。"""
    detail = (
        f"入金单={code} 缺边字段={missing_field} wallet_id={wallet_id} "
        f"sleeve_id={sleeve_id} 原因={reason}；口径={DEPOSIT_EQUITY_RULE}，余额与权益双零"
    )
    audit(conn, actor, "deposit_eq_edge_rejected", "wallet_tx", code, detail)
    conn.commit()


class WalletBody(BaseModel):
    code: str
    title: str
    kind: str = "hot"
    chain: str = "ethereum"
    address: str
    balance: float = 0
    status: str = "active"
    note: str = ""


class TxBody(BaseModel):
    code: str
    wallet_id: int
    kind: str
    amount: float
    tx_hash: str = ""
    sleeve_id: int | None = None
    note: str = ""


@router.get("")
def list_wallets(user=Depends(current_user)):
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM wallets ORDER BY id").fetchall()]


@router.post("")
def create_wallet(body: WalletBody, user=Depends(require_roles("admin"))):
    if body.kind not in WALLET_KINDS:
        raise HTTPException(400, "kind 非法")
    with connect() as conn:
        if conn.execute("SELECT 1 FROM wallets WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "code 已存在")
        cur = conn.execute(
            "INSERT INTO wallets(code,title,kind,chain,address,balance,status,note) VALUES(?,?,?,?,?,?,?,?)",
            (body.code, body.title, body.kind, body.chain, body.address, body.balance, body.status, body.note),
        )
        wid = cur.lastrowid
        audit(conn, user["username"], "create", "wallet", wid, body.code)
        conn.commit()
        return row_to_dict(conn.execute("SELECT * FROM wallets WHERE id=?", (wid,)).fetchone())


@router.get("/txs")
def list_txs(wallet_id: int | None = None, user=Depends(current_user)):
    sql = "SELECT * FROM wallet_txs WHERE 1=1"
    args: list = []
    if wallet_id:
        sql += " AND wallet_id=?"
        args.append(wallet_id)
    sql += " ORDER BY id DESC"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


@router.post("/txs")
def create_tx(body: TxBody, user=Depends(require_roles("admin", "trader"))):
    assert_writable_role(user["role"])
    if body.kind not in WALLET_TX_KINDS:
        raise HTTPException(400, "kind 非法")
    with connect() as conn:
        wallet = conn.execute("SELECT * FROM wallets WHERE id=?", (body.wallet_id,)).fetchone()
        if not wallet:
            raise HTTPException(404, "钱包不存在")
        if wallet["status"] != "active":
            raise HTTPException(409, "钱包不可用")
        if conn.execute("SELECT 1 FROM wallet_txs WHERE code=?", (body.code,)).fetchone():
            if body.kind == "deposit":
                # 同一入金指令重发（客户端重试 / 双路网关）：后到者零正式、仅留痕。
                _trace_deposit_reject(
                    conn, user["username"], body.code, body.wallet_id, body.sleeve_id,
                    "code/equity", "同一入金指令重复送达，后到者零正式",
                )
            raise HTTPException(409, "code 已存在")

        # 甲路径（当日拒改口）：deposit 必双边；缺权益边整笔回滚，wallet_txs 正式零增。
        # 乙路径（影子区）本修不启用；两路不得混用，禁止第三路。
        resource = holder = None
        claimed = False
        if body.kind == "deposit":
            if not body.sleeve_id:
                _trace_deposit_reject(
                    conn, user["username"], body.code, body.wallet_id, None,
                    "sleeve_id/equity", "deposit 未关联策略簿，权益边缺失",
                )
                raise HTTPException(409, "入金缺权益边：整笔回滚，流水未过账")
            sleeve = conn.execute("SELECT * FROM sleeves WHERE id=?", (body.sleeve_id,)).fetchone()
            if not sleeve:
                _trace_deposit_reject(
                    conn, user["username"], body.code, body.wallet_id, body.sleeve_id,
                    "equity", "关联策略簿不存在，权益边无处落",
                )
                raise HTTPException(409, "入金权益边不存在：整笔回滚，流水未过账")
            resource = deposit_eq_edge_resource(body.wallet_id, body.sleeve_id)
            holder = f"{user['username']}#{body.code}"
            if not _claim_deposit_eq_edge(conn, resource, holder):
                _trace_deposit_reject(
                    conn, user["username"], body.code, body.wallet_id, body.sleeve_id,
                    "equity", f"入金权益边互斥 {resource} 已被占用，后到者零正式",
                )
                raise HTTPException(409, "入金权益边互斥：后到者零正式，仅留痕")
            conn.commit()  # 先落互斥键（占键仅覆盖本次过账）
            claimed = True

        now = time.time()
        try:
            cur = conn.execute(
                "INSERT INTO wallet_txs(code,wallet_id,kind,amount,tx_hash,status,sleeve_id,created_at,note)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (body.code, body.wallet_id, body.kind, body.amount, body.tx_hash, "posted", body.sleeve_id, now, body.note),
            )
            tid = cur.lastrowid
            if body.kind == "deposit":
                # 漏写边补齐：余额与权益同事务双写，任一边失败整笔回滚。
                conn.execute(
                    "UPDATE wallets SET balance = balance + ? WHERE id=?",
                    (body.amount, body.wallet_id),
                )
                conn.execute(
                    "UPDATE sleeves SET base_equity = base_equity + ? WHERE id=?",
                    (body.amount, body.sleeve_id),
                )
            elif body.kind == "withdraw":
                dec = conn.execute(
                    "UPDATE wallets SET balance = balance - ? WHERE id=? AND balance >= ?",
                    (body.amount, body.wallet_id, body.amount),
                )
                if dec.rowcount == 0:
                    raise HTTPException(409, "余额不足")
                if body.sleeve_id:
                    conn.execute(
                        "UPDATE sleeves SET base_equity = base_equity - ? WHERE id=?",
                        (body.amount, body.sleeve_id),
                    )
            audit(conn, user["username"], "wallet_tx", "wallet_tx", tid, body.code)
            conn.commit()
        except sqlite3.IntegrityError:
            # 同一入金单并发送达：唯一键兜底，后到者零正式、仅留痕。
            conn.rollback()
            if claimed:
                _release_deposit_eq_edge(conn, resource, holder)
            _trace_deposit_reject(
                conn, user["username"], body.code, body.wallet_id, body.sleeve_id,
                "code/equity", "同一入金单重复过账，后到者零正式",
            )
            raise HTTPException(409, "入金权益边互斥：同一入金单后到者零正式")
        except HTTPException:
            conn.rollback()
            if claimed:
                _release_deposit_eq_edge(conn, resource, holder)
                conn.commit()
            raise
        except Exception:
            conn.rollback()
            if claimed:
                try:
                    _release_deposit_eq_edge(conn, resource, holder)
                    _trace_deposit_reject(
                        conn, user["username"], body.code, body.wallet_id, body.sleeve_id,
                        "equity", "流水与权益同事务双写失败，整笔回滚",
                    )
                except Exception:
                    pass
            raise
        finally:
            # 占键仅覆盖本次过账事务：顺序入金不受阻，并发的后到者已被零正式拦下。
            if claimed:
                try:
                    _release_deposit_eq_edge(conn, resource, holder)
                    conn.commit()
                except Exception:
                    pass
        return row_to_dict(conn.execute("SELECT * FROM wallet_txs WHERE id=?", (tid,)).fetchone())
