"""入金漏权益埋雷案 · BUGFIX-06 口径与复现/回归夹具索引。"""
from __future__ import annotations


def test_deposit_equity_rule_is_single_path():
    """当日拒改口：只走甲路径（整笔回滚），乙路径不启用，禁止第三路。"""
    import policies

    assert "整笔回滚" in policies.DEPOSIT_EQUITY_RULE
    assert "必双边" in policies.DEPOSIT_EQUITY_RULE


def test_deposit_equity_edge_mutex_key_shape():
    """缺陷互斥键「入金权益边互斥」按 (钱包, 策略簿) 定位。"""
    import wallets_svc

    assert wallets_svc.deposit_eq_edge_resource(1, 2) == "deposit_eq:1:2"


def test_bugfix06_fixtures_indexed():
    """三轨红夹具与并发对打入口须同时存在，分轨见红。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert (root / "tests" / "bug_dep_eq_red.py").exists()      # 甲：入金过账跳过权益加计
    assert (root / "tests" / "bug_dep_mgn_fake.py").exists()    # 乙：单边余额涨当权益已注资假绿
    assert (root / "tests" / "bug_dep_race.py").exists()        # 争用：入金权益边互斥无锁双成
    assert (root / "scripts" / "duel_dep_skip_eq_pack.py").exists()
