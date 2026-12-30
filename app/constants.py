"""Cinderhaven Velocity Tool — shared constants.

Extracted from velocity_tool.py lines 29-163. Every color, threshold,
retailer list, and status-color map lives here so both the legacy Streamlit
app and the new Dash app import from the same source of truth.

Color palette: Lailara Design System v2 — city-named color families.
"""

from __future__ import annotations

# ============================================================
# Lailara Design System v2 — color palette
# ============================================================

# Canvas
CANVAS       = "#f5f3ee"

# London greyscale
INK          = "#0d0d0d"   # London-5: chart titles, primary headings
TEXT         = "#333333"   # London-20: body text, secondary headings
TEXT_SEC     = "#595959"   # London-35: axis text, tick labels, chart subtitles
REFERENCE    = "#666666"   # London-40: reference lines (median, benchmark)
GREY         = "#666666"   # alias — legacy import compat (maps to London-40)
GREY_LIGHT   = "#d9d9d9"   # London-85: gridlines, hairline dividers
GREY_BG      = "#f2f2f2"   # London-95: alternating rows, soft surfaces
WHITE        = "#ffffff"
PAGE_BG      = "#f5f3ee"   # canvas — warm off-white replaces cold grey

# Brand red (Economist Red)
RED          = "#b04468"   # Tokyo-40 (berry): labels, values, text, 1px rules. Red-42 is for errors only (2027)
DARK_RED     = "#6f1037"   # Tokyo-20: emphasis, promo-backfired bars
BAR_RED      = "#8f2b4f"   # Tokyo-30: negative bar/point FILLS
ERROR_RED    = "#cc100a"   # Red-42: error messages only

# Accent — Chicago (blue)
CHICAGO      = "#1f2e7a"   # Chicago-20: primary button, chart anchor
CHICAGO_LT   = "#8e9ad0"   # Chicago-70: chart light pair

# Secondary — Hong Kong (teal)
TEAL         = "#00775a"   # HK-35: positive / safe / accent
HK_DARK      = "#195947"   # HK-20: chart dark pair
HK_LIGHT     = "#91bbaa"   # HK-70: chart light pair

# Secondary — Tokyo (berry/rose)
TOKYO        = "#b04468"   # Tokyo-40: contrast data, alert-adjacent
TOKYO_DARK   = "#6f1037"   # Tokyo-20: chart dark pair
TOKYO_LIGHT  = "#ee91ab"   # Tokyo-70: chart light pair

# Tertiary — Singapore (orange)
ORANGE       = "#3a8fd0"   # Sky-55: warning, warm emphasis
SG_DARK      = "#024671"   # Sky-20: chart dark pair
SG_LIGHT     = "#89c4f8"   # Sky-70: chart light pair

# Surface tints (step 95 — surface fills only, never data bars)
RED_FAINT    = "#fee8ed"   # Tokyo-95
GREEN_FAINT  = "#e1ede8"   # HK-95
ORANGE_FAINT = "#e4f2fe"   # Sky-95
DARK_RED_FAINT = "#fee8ed" # Tokyo-95

# Benchmark reference
BENCHMARK_REF = "#666666"  # London-40, dashed 2px — replaces old blue

# Fonts
FONT_SERIF   = "'Source Serif 4', Georgia, 'Times New Roman', serif"
FONT_SANS    = "'Source Sans 3', 'Source Sans Pro', 'Helvetica Neue', Helvetica, Arial, sans-serif"

# Categorical chart palette (paired: 5 families × 2 stops)
CHART_PALETTE = [
    "#1f2e7a",  # Chicago-20
    "#8e9ad0",  # Chicago-70
    "#195947",  # HK-20
    "#91bbaa",  # HK-70
    "#6f1037",  # Tokyo-20
    "#ee91ab",  # Tokyo-70
    "#024671",  # Sky-20
    "#89c4f8",  # Sky-70
    "#8e0b07",  # Red-20
    "#ee8880",  # Red-70
]

# Trend line palette (distinct hues for multi-SKU line charts)
TREND_PALETTE = [
    "#1f2e7a",  # Chicago-20
    "#195947",  # HK-20
    "#6f1037",  # Tokyo-20
    "#024671",  # Sky-20
    "#8e0b07",  # Red-20
    "#8e9ad0",  # Chicago-70
    "#91bbaa",  # HK-70
    "#ee91ab",  # Tokyo-70
]

# ============================================================
# Policy thresholds
# ============================================================
# Centralized policy thresholds. Every classifier function and every legend
# string reads from this dict -- change a number here and the entire app
# (logic + on-screen explanation) stays in sync.

THRESHOLDS = {
    # Production Planning: 4-week trend vs prior 4 weeks
    "production_trend_accel":   0.15,   # > +15% -> Accelerating
    "production_trend_decel":  -0.15,   # < -15% -> Decelerating
    # Launch Health: current velocity vs initial-4-weeks and benchmark
    "launch_on_track":          0.85,   # >=85% retention required for On Track
    "launch_failing":           0.70,   # <70% of benchmark -> Failing
    # Pricing Power: post-promo recovery vs pre-promo baseline
    "pricing_full_recovery":    0.95,   # >=95% -> Full
    "pricing_slow_recovery":    0.80,   # <80% -> Slow
    # Distribution Pruning, By SKU: % of stores below threshold
    "pruning_sku_critical":     0.50,   # >=50% -> Critical
    "pruning_sku_concerning":   0.25,   # 25-49% -> Concerning
    # Distribution Pruning, By Store: count of SKUs below threshold
    "pruning_store_critical":   3,      # >=3 SKUs -> Critical
    "pruning_store_concerning": 1,      # 1-2 SKUs -> Concerning
    # Shelf Defense: warning band as multiple of delisting threshold
    "shelf_warning_mult":       1.5,    # warning zone = [thr, 1.5*thr] AND declining
    # Promo ROI: cutoff between "marginal positive" and "strong" returns
    "roi_strong":               1.0,    # ROI > 100% (>1.0) -> Strong; 0-100% -> Marginal; <0% -> Negative
    # Production: seasonal factor clipping range
    "seasonal_clip_lower":      0.5,    # floor for year-over-year ratio
    "seasonal_clip_upper":      2.0,    # cap for year-over-year ratio
    # Promo ROI: baseline/post-promo window days
    "promo_baseline_days":      28,     # 4 weeks before promo start
    "promo_post_start_days":    7,      # first day of post-promo window (after end)
    "promo_post_end_days":      21,     # last day of post-promo window (after end)
    # Pricing Power: minimum discount to compute meaningful elasticity
    "pricing_min_discount":     0.01,   # ignore promos with <1% avg discount
}

# ============================================================
# Decisions
# ============================================================

PORTFOLIO_HEALTH = "How healthy is my portfolio?"

DECISIONS = [
    "Is this SKU at risk of being delisted?",
    "How much should I produce over the next 4 weeks?",
    "Did my last promotion pay off?",
    "Which stores should I expand into next?",
    "Which stores aren't earning their shelf space?",
    "Which SKUs should I cut or keep?",
    "Is my new launch on track?",
    "Do I have pricing power on this SKU?",
    "Is my data trustworthy?",
]
DECISION_TITLES = {
    DECISIONS[0]: "Shelf Defense",
    DECISIONS[1]: "Production Planning: Next 4 Weeks",
    DECISIONS[2]: "Promo ROI",
    DECISIONS[3]: "Distribution Expansion",
    DECISIONS[4]: "Distribution Pruning",
    DECISIONS[5]: "SKU Rationalization",
    DECISIONS[6]: "Launch Health",
    DECISIONS[7]: "Pricing Power",
    DECISIONS[8]: "Data Quality",
}

# ============================================================
# Retailer lists and thresholds
# ============================================================

PHYSICAL_RETAILERS = ["Walmart", "Costco", "Whole Foods", "Kroger", "Sprouts", "Regional"]
ALL_PHYSICAL_OR_AGG = [
    "Walmart", "Costco", "Whole Foods", "Kroger", "Sprouts",
    "Regional", "UNFI", "KeHE", "DTC",
]

# Shown wherever a threshold is shown. No published source backs the numbers,
# so none is cited.
THRESHOLD_NOTE = (
    "These thresholds are our settings for this synthetic demo, not any "
    "retailer's published hurdle."
)
SYNTHETIC_NOTE = (
    "Demo: Cinderhaven Provisions is a fictional brand and all data is synthetic."
)

RETAILER_THRESHOLDS = {
    "Walmart":     2.5,   # conventional grocery floor, condiment/sauce category
    "Costco":      10.0,  # club channel — 25x grocery velocity, higher floor
    "Whole Foods": 1.5,   # specialty/premium, lower volume tolerated
    "Kroger":      2.5,   # conventional grocery, similar to Walmart
    "Sprouts":     1.5,   # natural/specialty, similar to Whole Foods
    "Regional":    1.5,   # small chains, lower expectations
}

REGIONAL_CHAINS = (
    "Regional Group",
)

# Keys match dim_stores.volume_tier. They were "A"/"B"/"C" until 2026-12-03, which
# matched no row, so every store silently got 1.0.
VOLUME_TIER_MULT = {"high": 1.3, "medium": 1.0, "low": 0.7}

LAUNCH_BENCHMARK = 4.0

# Promo ROI: fallback gross margin on wholesale price, used ONLY when a SKU's
# real cogs_per_unit / margin_per_unit is not supplied. The live query joins
# dim_products for real per-SKU COGS, so this fallback is a safety net for
# older baked snapshots. Assumption — confirm against Cinderhaven's cost data.
PROMO_DEFAULT_GROSS_MARGIN = 0.40

# ============================================================
# Category mapping (product_line → market category)
# ============================================================

CATEGORY_MAP = {
    "Artisan Sauces":        "Sauces & Marinades",
    "Specialty Condiments":  "Condiments & Dressings",
    "Pantry Staples":        "Dry Grocery & Baking",
}

# ============================================================
# Status -> bar/line/text color
# ============================================================
# Universal color rule across the app:
#   TEAL    = positive / good / healthy
#   BAR_RED = negative / bad / problem (bar & point FILLS; RED is ink-only)
#   ORANGE  = caution / watch / mixed
#   NAVY_MED = neutral / stable / informational

SHELF_STATUS_COLORS = {"At Risk": BAR_RED, "Warning": ORANGE, "Safe": TEAL}
# Production: accelerating velocity is GOOD news (your product is selling),
# decelerating is BAD (slowing down), stable is neutral.
PRODUCTION_STATUS_COLORS = {"Accelerating": TEAL, "Decelerating": BAR_RED, "Stable": CHICAGO}
# Pruning: Mild still means "some stores below threshold" -- that's a small
# concern, not a positive, so it reads as neutral (navy) rather than teal.
PRUNING_SEVERITY_COLORS = {"Critical": BAR_RED, "Concerning": ORANGE, "Mild": CHICAGO}

# ============================================================
# Status -> (row bg, row text) for colored tables
# ============================================================

SHELF_ROW = {
    "At Risk": (RED_FAINT, RED),
    "Warning": (ORANGE_FAINT, ORANGE),
    "Safe":    (GREEN_FAINT, TEAL),
}
PRODUCTION_ROW = {
    "Accelerating": (GREEN_FAINT, TEAL),
    "Decelerating": (RED_FAINT, RED),
    "Stable":       (GREY_BG, CHICAGO),
}
PRUNING_ROW = {
    "Critical":   (RED_FAINT, RED),
    "Concerning": (ORANGE_FAINT, ORANGE),
    "Mild":       (GREY_BG, CHICAGO),
}

# ============================================================
# Retailer -> brand color (for grouped charts)
# ============================================================

RETAILER_COLORS = {
    "Walmart":     CHICAGO,       # Chicago-20
    "Costco":      HK_DARK,       # HK-20
    "Whole Foods": SG_DARK,       # SG-20
    "Kroger":      TOKYO_DARK,    # Tokyo-20
    "Sprouts":     TEAL,          # HK-35
    "Regional":    CHICAGO_LT,    # Chicago-70
    "UNFI":        GREY,          # London-40
    "KeHE":        SG_LIGHT,      # SG-70
    "DTC":         TOKYO_LIGHT,   # Tokyo-70
}
