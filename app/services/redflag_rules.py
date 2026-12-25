"""Deterministic red-flag rules over Python-computed ratios. Thresholds are rules of thumb, not law:
they are tuned for non-financial companies (banks need different leverage/liquidity rules)."""

T = {
    "margin_drop_medium": 2.0, "margin_drop_high": 5.0,       # percentage points
    "de_medium": 1.0, "de_high": 2.0, "de_rise_pct": 25.0,
    "current_medium": 1.0, "current_high": 0.8,
    "coverage_medium": 3.0, "coverage_high": 1.5,
    "ocf_ratio_medium": 0.5,
    "revenue_drop_high": -10.0,
    "debt_growth_medium": 25.0, "debt_growth_high": 75.0, "interest_growth": 50.0, "cash_drop": -50.0, "revenue_jump": 50.0,
    "profit_jump": 100.0, "profit_drop": -50.0, "diverge": 10.0, "tax_low": 5.0, "tax_high": 50.0,
    "contingent_medium": 25.0, "contingent_high": 50.0,
}


def evaluate_rules(v) -> list[dict]:
    """v(name, period) -> float | None. Returns [{category, severity, description, ratios: [(name, period)]}]."""
    flags = []

    def flag(cat, sev, desc, *ratios):
        flags.append({"category": cat, "severity": sev, "description": desc, "ratios": list(ratios)})

    g = v("revenue_growth_pct", "current")
    if g is not None and g < 0:
        flag("revenue_decline", "high" if g <= T["revenue_drop_high"] else "medium",
             f"Revenue declined {abs(g):.1f}% year over year.", ("revenue_growth_pct", "current"))

    for name, label, cat in (("net_margin_pct", "Net margin", "margin_compression"),
                             ("operating_margin_pct", "Operating margin", "margin_compression")):
        cur, prev = v(name, "current"), v(name, "previous")
        if cur is not None and prev is not None and prev - cur >= T["margin_drop_medium"]:
            sev = "high" if prev - cur >= T["margin_drop_high"] else "medium"
            flag(cat, sev, f"{label} fell from {prev:.1f}% to {cur:.1f}% ({prev - cur:.1f} percentage points).",
                 (name, "current"), (name, "previous"))

    nm = v("net_margin_pct", "current")
    if nm is not None and nm < 0:
        flag("net_loss", "high", f"The company reported a net loss (net margin {nm:.1f}%).", ("net_margin_pct", "current"))

    de, de_prev = v("debt_to_equity", "current"), v("debt_to_equity", "previous")
    if de is not None:
        if de > T["de_high"]:
            flag("high_leverage", "high", f"Debt-to-equity is {de:.2f}, above {T['de_high']}.", ("debt_to_equity", "current"))
        elif de > T["de_medium"]:
            flag("high_leverage", "medium", f"Debt-to-equity is {de:.2f}, above {T['de_medium']}.", ("debt_to_equity", "current"))
        if de_prev and de > 0.3 and (de - de_prev) / de_prev * 100 >= T["de_rise_pct"]:
            flag("rising_debt", "medium", f"Debt-to-equity rose from {de_prev:.2f} to {de:.2f}.",
                 ("debt_to_equity", "current"), ("debt_to_equity", "previous"))

    cr = v("current_ratio", "current")
    if cr is not None and cr < T["current_medium"]:
        flag("liquidity", "high" if cr < T["current_high"] else "medium",
             f"Current ratio is {cr:.2f}; current liabilities exceed current assets.", ("current_ratio", "current"))

    ic = v("interest_coverage", "current")
    if ic is not None and ic < T["coverage_medium"]:
        flag("debt_servicing", "high" if ic < T["coverage_high"] else "medium",
             f"Interest coverage is only {ic:.2f}x.", ("interest_coverage", "current"))

    oc = v("ocf_to_net_profit", "current")
    if oc is not None and oc < T["ocf_ratio_medium"]:
        flag("earnings_quality", "high" if oc < 0 else "medium",
             f"Operating cash flow is only {oc:.2f}x of net profit, so earnings are weakly backed by cash.",
             ("ocf_to_net_profit", "current"))

    # ---- unusual patterns and anomalies
    if de is not None and de < 0:
        flag("negative_equity", "high", "Shareholders' equity is negative (debt-to-equity is below zero).", ("debt_to_equity", "current"))
    dg = v("total_debt_growth_pct", "current")
    if dg is not None and dg >= T["debt_growth_medium"]:
        flag("debt_growth", "high" if dg >= T["debt_growth_high"] else "medium", f"Total borrowings grew {dg:.1f}% year over year.", ("total_debt_growth_pct", "current"))
    ig = v("interest_expense_growth_pct", "current")
    if ig is not None and ig >= T["interest_growth"]:
        flag("interest_burden", "medium", f"Finance costs rose {ig:.1f}% year over year.", ("interest_expense_growth_pct", "current"))
    cg = v("cash_growth_pct", "current")
    if cg is not None and cg <= T["cash_drop"]:
        flag("cash_decline", "medium", f"Cash and equivalents fell {abs(cg):.1f}% year over year.", ("cash_growth_pct", "current"))
    rg = v("revenue_growth_pct", "current")
    if rg is not None and rg >= T["revenue_jump"]:
        flag("unusual_revenue_jump", "low", f"Revenue jumped {rg:.1f}%; check for acquisitions or one-off items.", ("revenue_growth_pct", "current"))
    pg = v("net_profit_growth_pct", "current")
    if pg is not None and (pg >= T["profit_jump"] or pg <= T["profit_drop"]):
        flag("profit_swing", "medium", f"Net profit changed {pg:+.1f}% year over year, an unusually large swing.", ("net_profit_growth_pct", "current"))
    og = v("ocf_growth_pct", "current")
    if pg is not None and og is not None and pg >= T["diverge"] and og <= -T["diverge"]:
        flag("profit_cash_divergence", "medium", f"Net profit rose {pg:.1f}% while operating cash flow fell {abs(og):.1f}%.",
             ("net_profit_growth_pct", "current"), ("ocf_growth_pct", "current"))
    tr = v("effective_tax_rate_pct", "current")
    if tr is not None and (tr < T["tax_low"] or tr > T["tax_high"]):
        flag("unusual_tax_rate", "low", f"The effective tax rate is {tr:.1f}%, outside the usual range.", ("effective_tax_rate_pct", "current"))
    ct = v("contingent_to_equity_pct", "current")
    if ct is not None and ct >= T["contingent_medium"]:
        flag("contingent_liabilities", "high" if ct >= T["contingent_high"] else "medium",
             f"Contingent liabilities equal {ct:.1f}% of total equity.", ("contingent_to_equity_pct", "current"))
    return flags
