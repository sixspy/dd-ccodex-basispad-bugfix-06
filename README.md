# 永续纸面基差台（basispad）

**所属领域：其它垂类行业 · 子方向：web3 区块链 量化交易**

全栈产品：永续标的台账 → 策略纸面簿 → 委托与撮合 → 成交回写 → 资金费率计提 → 标记价盯市 → 保证金与强平队列 → 结算封批 → 链上出入金纸面台账 → 风控限额。

## 骨架一句话

量化纸面台按永续标的与策略簿下单撮合，资金费率与标记价同源入账，结算封批与强平队列互锁，链上出入金只记账不直连主网。

## H3 切口候选（写路径互斥 · 须择一）

1. **结算封批**：同事务写入正式结算批次并锁住费率/盯市快照，或只写影子结算草案、升正时原子落正式区（正式区升正前零改）。
2. **强平执行**：同事务立即写正式强平成交并扣减保证金，或影子强平草案确认后原子落正式强平。
3. **资金费率计提**：同事务写正式费率台账行，或影子计提草案升正。

正确性口径只能走甲乙中的一种且两边不得混用。

## 一键起环境

```bash
docker compose up -d --build
```

浏览器：http://localhost:11740

- `admin` / `admin123`（管理员）
- `trader` / `trader123`（交易员）
- `viewer` / `viewer123`（只读）

## 本地开发

```powershell
cd projects/19-basispad
$env:PYTHONPATH="backend"
python -m uvicorn app:app --app-dir backend --reload --port 8040
python -m pytest
python scripts/count_loc.py
```

## 空桩

- 链上预言机桥（`chain_oracle`）
- 中心化所行情桥（`cex_bridge`）

接口固定返回 501，题面可点名。

## BUGFIX-06 · 入金漏权益埋雷案（本枪独用口径）

埋雷点：`wallet_txs` 的 deposit 分支注释掉权益更新 —— 入金成功后 `wallets.balance` 增加，
`sleeves.base_equity` 原值不动，形成「流水正式在而权益正式未加」的单边账。

权益修锚：**入金缺权益边必须整笔回滚**。本修只走甲路径：

- `deposit` 必双边：`wallet_txs` 正式流水与 `sleeves.base_equity` 加计同事务双写；
- 缺权益边（未关联策略簿 / 策略簿不存在）整笔回滚，正式流水零增，余额与权益双零；
- 缺陷互斥键「入金权益边互斥」（`deposit_eq:<wallet>:<sleeve>`）上后到者零正式、仅留痕；
- 被拒入金写 `deposit_eq_edge_rejected` 审计痕，点名入金单与缺边字段，供交班；
- 页面（总览 / 时间线 / 链上出入金 / 策略纸面簿 / 保证金强平）只展示同源头寸，
  不把单边余额上涨充作已注资；时间线只纳入正式过账流水。

本修权益回滚叙事不借邻修：撤单禁撮、结算封批、强平执行的口径不在此处改写。
乙路径（入金流水进影子区、正式权益零改待原子双写）本修不启用；两路不得混用，禁止第三路。

复现与回归夹具（分轨见红）：

- `tests/bug_dep_eq_red.py` —— 甲：入金过账跳过权益加计；
- `tests/bug_dep_mgn_fake.py` —— 乙：保证金页把单边余额涨当权益已注资假绿；
- `tests/bug_dep_race.py` —— 争用：两路「入金权益边互斥」无锁双成；
- `scripts/duel_dep_skip_eq_pack.py` —— 并发对打入口。

