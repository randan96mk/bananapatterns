"""📘 Every strategy has its block in the strategy guide (frontend/src/components/StrategyGuide.jsx, id guide-<key>) and the
guide's live settings endpoint answers for each one. A new strategy goes into STRATEGIES and gets its block (CLAUDE.md)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "frontend" / "src" / "components" / "StrategyGuide.jsx"

# key -> the strategy's main module (the guide block's id is guide-<key>)
STRATEGIES = {
    "breakout": "backend/engine/trend_breakout.py",
    "options": "backend/options/rangebrk.py",
    "pebuy": "backend/crypto/pebuy.py",
    "strangle": "backend/crypto/strangle.py",
    "goldbrk": "backend/crypto/goldbrk.py",
    "dailysell": "backend/crypto/dailysell.py",
    "sweeps": "backend/crypto/signals.py",
    "tips": "backend/tips/plan.py",
    "legacy": "backend/crypto/scalper.py",
}


def test_every_strategy_has_a_guide_block():
    text = GUIDE.read_text(encoding="utf-8")
    for key, module in STRATEGIES.items():
        assert (ROOT / module).is_file(), f"{module} is gone: update STRATEGIES"
        assert f"id: 'guide-{key}'" in text, f"StrategyGuide.jsx has no block for {key} (id guide-{key})"


def test_no_guide_block_without_a_registered_strategy():
    text = GUIDE.read_text(encoding="utf-8")
    ids = set(re.findall(r"id: 'guide-([a-z0-9_-]+)'", text))
    assert ids == set(STRATEGIES), f"blocks {sorted(ids)} vs STRATEGIES {sorted(STRATEGIES)}"


def test_the_how_it_works_links_point_at_blocks():
    src = ROOT / "frontend" / "src" / "components"
    for f, key in (("StrangleSellerPage.jsx", "strangle"), ("PeBuyerPage.jsx", "pebuy"), ("GoldBreakoutPage.jsx", "goldbrk"),
                   ("DailySellerPage.jsx", "dailysell"), ("OptionsPage.jsx", "options")):
        assert f'GuideLink id="guide-{key}"' in (src / f).read_text(encoding="utf-8")


def test_guide_endpoint_has_every_strategy():
    from backend.api import routes
    from backend.config import AppConfig

    class _S:
        config = AppConfig()

    orig = routes.S
    routes.S = lambda: _S()
    try:
        d = routes.strategies_guide()
    finally:
        routes.S = orig
    assert set(d) == set(STRATEGIES)
    assert d["strangle"]["rules"]["premium_cap"] > 0 and d["pebuy"]["rules"]["size"] > 0
    assert d["goldbrk"]["rules"]["r_cap"] > 0 and d["goldbrk"]["split"] == {"a": 500, "b": 500} and d["dailysell"]["rules"]["target_delta"] > 0
    assert d["options"]["rules"]["delta"] == 0.7 and d["options"]["rules"]["stop_pts"] == 35.0 and d["options"]["switches"]["real"] is False
