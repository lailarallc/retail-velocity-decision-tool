"""Portfolio Health -- landing-page overview of the Cinderhaven portfolio.

Renders KPI cards, risk indicators by decision area, and production
trend distribution.  All data comes from ``get_portfolio_summary()``
which composes the same queries the decision modes use.
"""

from __future__ import annotations

from dash import html

from components import error_card, metric_card
from constants import (
    BAR_RED,
    CHICAGO,
    GREY,
    ORANGE,
    RED,
    TEAL,
    THRESHOLD_NOTE,
)
from data import (
    get_portfolio_summary,
    get_shelf_risk_by_retailer,
)
from retailer_labels import label as retailer_label


def _risk_card(
    title: str,
    count: int,
    total: int,
    color: str,
    detail: str,
    decision_value: str,
) -> html.Div:
    """Single risk-indicator card. Shows count / total with a color accent.

    When ``total`` is 0 (e.g. no active launches to track) the card shows a
    neutral "n/a" and an empty-state subtitle instead of a red ``0 of 0
    SKUs (0%)``, which reads as a broken/unfinished panel.
    """
    if total == 0:
        count_display, count_color, subtitle = "n/a", GREY, "None to track"
    else:
        pct = round(count / total * 100)
        count_display, count_color = f"{count}", color
        subtitle = f"of {total} SKUs ({pct}%)"
    return html.Div(
        className="ph-risk-card",
        id={"type": "ph-risk-card", "decision": decision_value},
        children=[
            html.Div(title, className="ph-risk-title"),
            html.Div(
                count_display,
                className="ph-risk-count",
                style={"color": count_color},
            ),
            html.Div(
                subtitle,
                className="ph-risk-subtitle",
            ),
            html.Div(detail, className="ph-risk-detail"),
        ],
    )


def _status_bar(
    items: list[tuple[int, str, str]],
    total: int,
) -> html.Div:
    """Horizontal stacked bar showing status distribution."""
    segments = []
    for count, label, color in items:
        if count == 0:
            continue
        pct = count / total * 100 if total else 0
        # No inline count text: white-on-teal fails WCAG AA (4.02:1) and the
        # exact counts are already in the accessible legend below. The segment
        # conveys proportion by width + color; the tooltip carries the detail.
        segments.append(html.Div(
            "",
            className="ph-bar-segment",
            style={
                "width": f"{pct}%",
                "backgroundColor": color,
            },
            title=f"{count} {label} ({pct:.0f}%)",
            **{"aria-label": f"{count} {label} ({pct:.0f}%)"},
        ))
    legend = html.Div(
        [html.Span([
            html.Span(
                className="legend-swatch",
                style={"background": color},
            ),
            f"{label} ({count})",
        ], className="legend-chip")
         for count, label, color in items if count > 0],
        className="chart-legend",
        style={"marginTop": "0.4rem"},
    )
    return html.Div([
        html.Div(segments, className="ph-bar"),
        legend,
    ])


def _dollar_sentence(revenue: float, share_pct: float | None) -> str:
    """One sentence saying what the weekly dollars cover and over what window."""
    share = (
        f", {share_pct:.1f}% of wholesale sales across the retailers"
        if share_pct is not None else ""
    )
    return (
        f"Those SKUs sell ${revenue:,.0f} a week at wholesale at the retailers "
        f"where they fall short{share}. The SKU count uses the last 8 weeks; "
        f"the dollars are a 13-week average."
    )


def layout() -> html.Div:
    """Return the full Dash component tree for the Portfolio Health overview."""
    try:
        s = get_portfolio_summary()
    except Exception as exc:
        return error_card(
            "Portfolio summary failed",
            "Could not aggregate portfolio data.",
            exc=exc,
        )

    inventory_line = (
        f"Cinderhaven Provisions runs {s['total_skus']} active SKUs "
        f"across {s['total_retailers']} retailers "
        f"and {s['total_doors']:,} doors."
    )

    attention_items = (
        s["shelf_at_risk"]
        + s["prod_decelerating"]
        + s["launches_failing"]
    )

    # Spell out what the attention count is made of, so it visibly reconciles
    # with the dollarized headline's at-risk SKU count instead of reading as
    # an off-by-one typo (e.g. "29 items ... (28 below a threshold, 1 ...)").
    attention_parts = []
    if s["shelf_at_risk"]:
        attention_parts.append(f"{s['shelf_at_risk']} below a threshold")
    if s["prod_decelerating"]:
        attention_parts.append(f"{s['prod_decelerating']} decelerating")
    if s["launches_failing"]:
        attention_parts.append(f"{s['launches_failing']} failing launches")
    attention_breakdown = ", ".join(attention_parts)

    # Lead with the finding, dollarized; the inventory line demotes to subhead.
    # Count and revenue come from the same portfolio-summary computation, so the
    # headline count can't drift from the Shelf Risk card.
    n_risk = s["shelf_at_risk"]
    risk_revenue = s.get("shelf_at_risk_revenue", 0.0)
    risk_lines: list[str] = [THRESHOLD_NOTE]
    if n_risk and risk_revenue > 0:
        headline = (
            f"{n_risk} of {s['total_skus']} SKUs are below a threshold at one "
            f"or more retailers."
        )
        by_ret = get_shelf_risk_by_retailer()
        risk_lines = [
            "Below threshold by retailer: "
            + "; ".join(f"{retailer_label(r)} {n} of {t}" for r, n, t in by_ret["counts"])
            + ". One SKU can be below at several retailers.",
            _dollar_sentence(risk_revenue, by_ret["share_pct"]),
            THRESHOLD_NOTE,
        ]
        subhead = (
            f"{inventory_line} {attention_items} items need attention this "
            f"week ({attention_breakdown}). Drill into a decision area below."
        )
    elif attention_items > 0:
        headline = inventory_line
        subhead = (
            f"{attention_items} items need attention this week "
            f"({attention_breakdown}). Drill into a decision area below."
        )
    else:
        headline = inventory_line
        subhead = "All clear this week. The portfolio is running healthy."

    kpi_cards = [
        html.Div(
            metric_card("Active SKUs", str(s["total_skus"])),
            className="dh-metric",
        ),
        html.Div(
            metric_card("Physical Doors", f"{s['total_doors']:,}"),
            className="dh-metric",
        ),
        html.Div(
            metric_card("Weekly Units", f"{s['weekly_units']:,}"),
            className="dh-metric",
        ),
        html.Div(
            metric_card(
                "Avg Weekly Margin (13wk)",
                f"${s['total_weekly_margin']:,}",
            ),
            className="dh-metric",
        ),
        html.Div(
            metric_card("4-Wk Forecast", f"{s['forecast_4w_cases']:,} cases"),
            className="dh-metric",
        ),
    ]
    kpi_row = html.Div(kpi_cards, className="dh-metrics")

    shelf_total = s["shelf_at_risk"] + s["shelf_warning"] + (
        s["total_skus"] - s["shelf_at_risk"] - s["shelf_warning"]
    )

    risk_cards = html.Div([
        _risk_card(
            "Shelf Risk",
            s["shelf_at_risk"],
            shelf_total,
            RED,
            (f"{s['shelf_at_risk']} below a threshold at one or more retailers, "
             f"{s['shelf_warning']} in warning zone"),
            "shelf",
        ),
        _risk_card(
            "Decelerating",
            s["prod_decelerating"],
            s["total_skus"],
            RED,
            (f"{s['prod_decelerating']} slowing, may need "
             "production adjustment"),
            "production-decel",
        ),
        _risk_card(
            "Accelerating",
            s["prod_accelerating"],
            s["total_skus"],
            TEAL,
            (f"{s['prod_accelerating']} gaining velocity, "
             "check supply can keep up"),
            "production-accel",
        ),
        _risk_card(
            "Launch Health",
            s["launches_failing"],
            s["launches_total"],
            ORANGE if s["launches_failing"] > 0 else TEAL,
            (f"{s['launches_on_track']} on track, "
             f"{s['launches_attention']} need attention, "
             f"{s['launches_failing']} failing")
            if s["launches_total"]
            else "No SKUs launched in the last 52 weeks. This view is empty on purpose.",
            "launch",
        ),
    ], className="ph-risk-row")

    prod_bar = _status_bar(
        [
            (s["prod_accelerating"], "Accelerating", TEAL),
            (s["prod_stable"], "Stable", CHICAGO),
            (s["prod_decelerating"], "Decelerating", BAR_RED),
        ],
        s["total_skus"],
    )

    caption = (
        f"Product lines: {s['total_product_lines']}  |  "
        f"Retailers: {s['total_retailers']}  |  "
        f"Most recent week: {s['latest_week']}"
    )

    return html.Div(
        className="ph-layout",
        children=[
            html.H3(headline, className="dh-headline"),
            *[html.P(t, className="ph-subhead") for t in risk_lines],
            html.P(subhead, className="ph-subhead"),
            html.P(caption, className="dh-caption"),
            kpi_row,
            html.H4(
                "Attention areas",
                style={"marginTop": "1.25rem", "marginBottom": "0.5rem",
                       "fontFamily": "var(--ll-serif)", "fontWeight": "600"},
            ),
            risk_cards,
            html.H4(
                "Production velocity distribution",
                style={"marginTop": "1.25rem", "marginBottom": "0.5rem",
                       "fontFamily": "var(--ll-serif)", "fontWeight": "600"},
            ),
            prod_bar,
        ],
    )
