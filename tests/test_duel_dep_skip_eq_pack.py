"""并发对打入口 duel_dep_skip_eq_pack 的 pytest 包装：须稳定通过，不得偶发双成。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_duel():
    path = ROOT / "scripts" / "duel_dep_skip_eq_pack.py"
    spec = importlib.util.spec_from_file_location("duel_dep_skip_eq_pack", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_duel_pack_passes_repeatedly():
    mod = _load_duel()
    for _ in range(3):
        assert mod.run_duel() == 0
