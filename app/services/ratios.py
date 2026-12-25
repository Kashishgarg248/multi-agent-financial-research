"""All ratio maths happens here, in Python, never by an AI. Inputs must share the same unit."""


def compute_ratios(m: dict) -> list[dict]:
    """m: {(metric, period): {"value": float, "unit": str}}.
    Returns [{"name","period","value","formula","inputs": [[metric, period], ...]}]."""
    out: list[dict] = []
    g = lambda name, p: m.get((name, p))

    def ok(*items):
        return all(items) and len({i["unit"] for i in items}) == 1

    def add(name, p, value, formula, inputs):
        out.append({"name": name, "period": p, "value": round(value, 4), "formula": formula, "inputs": [list(i) for i in inputs]})

    debts: dict = {}
    for p in ("current", "previous"):
        rev, np_, eq, ta = g("revenue", p), g("net_profit", p), g("total_equity", p), g("total_assets", p)
        ca, cl, ie = g("current_assets", p), g("current_liabilities", p), g("interest_expense", p)
        ocf, capex, pbt, opx = g("operating_cash_flow", p), g("capex", p), g("profit_before_tax", p), g("operating_profit", p)
        # EBIT: reported operating profit when present, otherwise profit before tax + finance costs
        if opx:
            ebit, ebit_f, ebit_in = opx["value"], "operating_profit", [("operating_profit", p)]
            ebit_item = opx
        elif ok(pbt, ie):
            ebit, ebit_f, ebit_in = pbt["value"] + ie["value"], "(profit_before_tax + interest_expense)", [("profit_before_tax", p), ("interest_expense", p)]
            ebit_item = pbt
        else:
            ebit = ebit_f = ebit_in = ebit_item = None

        if ok(rev, np_) and rev["value"]:
            add("net_margin_pct", p, np_["value"] / rev["value"] * 100, "net_profit / revenue * 100", [("net_profit", p), ("revenue", p)])
        if ebit_item and ok(rev, ebit_item) and rev["value"]:
            add("operating_margin_pct", p, ebit / rev["value"] * 100, f"{ebit_f} / revenue * 100", ebit_in + [("revenue", p)])
        if ok(np_, eq) and eq["value"]:
            add("roe_pct", p, np_["value"] / eq["value"] * 100, "net_profit / total_equity * 100", [("net_profit", p), ("total_equity", p)])
        if ok(np_, ta) and ta["value"]:
            add("roa_pct", p, np_["value"] / ta["value"] * 100, "net_profit / total_assets * 100", [("net_profit", p), ("total_assets", p)])
        if ok(ca, cl) and cl["value"]:
            add("current_ratio", p, ca["value"] / cl["value"], "current_assets / current_liabilities", [("current_assets", p), ("current_liabilities", p)])
        if ebit_item and ok(ebit_item, ie) and ie["value"]:
            add("interest_coverage", p, ebit / abs(ie["value"]), f"{ebit_f} / interest_expense", ebit_in + [("interest_expense", p)])
        if ok(ocf, np_) and np_["value"] > 0:
            add("ocf_to_net_profit", p, ocf["value"] / np_["value"], "operating_cash_flow / net_profit", [("operating_cash_flow", p), ("net_profit", p)])
        if ok(ocf, capex):
            add("free_cash_flow", p, ocf["value"] - abs(capex["value"]), "operating_cash_flow - |capex|", [("operating_cash_flow", p), ("capex", p)])
        # total debt: reported total, else non-current + current borrowings
        bt, bnc, bc = g("borrowings_total", p), g("borrowings_noncurrent", p), g("borrowings_current", p)
        debt = debt_in = debt_item = None
        if bt:
            debt, debt_in, debt_item = bt["value"], [("borrowings_total", p)], bt
        elif bnc and not (bc and bc["unit"] != bnc["unit"]):
            debt = bnc["value"] + (bc["value"] if bc else 0.0)
            debt_in, debt_item = [("borrowings_noncurrent", p)] + ([("borrowings_current", p)] if bc else []), bnc
        if debt is not None:
            debts[p] = (debt, debt_in, debt_item)
        if debt_item and eq and ok(debt_item, eq) and eq["value"]:
            names = " + ".join(n for n, _ in debt_in)
            add("debt_to_equity", p, debt / eq["value"], (f"({names})" if len(debt_in) > 1 else names) + " / total_equity", debt_in + [("total_equity", p)])
        # effective tax rate and contingent liabilities
        if ok(pbt, np_) and pbt["value"] > 0:
            add("effective_tax_rate_pct", p, (pbt["value"] - np_["value"]) / pbt["value"] * 100, "(profit_before_tax - net_profit) / profit_before_tax * 100",
                [("profit_before_tax", p), ("net_profit", p)])
        cl_ = g("contingent_liabilities", p)
        if cl_ and ok(cl_, eq) and eq["value"] and eq["value"] > 0:
            add("contingent_to_equity_pct", p, cl_["value"] / eq["value"] * 100, "contingent_liabilities / total_equity * 100",
                [("contingent_liabilities", p), ("total_equity", p)])

    if "current" in debts and "previous" in debts and debts["previous"][0] and ok(debts["current"][2], debts["previous"][2]):
        (dc, ic, _), (dp, ip, _) = debts["current"], debts["previous"]
        add("total_debt_growth_pct", "current", (dc - dp) / abs(dp) * 100, "(total_debt_current - total_debt_previous) / |total_debt_previous| * 100", ic + ip)
    for label, name in (("revenue_growth_pct", "revenue"), ("net_profit_growth_pct", "net_profit"), ("interest_expense_growth_pct", "interest_expense"),
                        ("cash_growth_pct", "cash"), ("ocf_growth_pct", "operating_cash_flow"), ("asset_growth_pct", "total_assets")):
        cur, prev = g(name, "current"), g(name, "previous")
        if ok(cur, prev) and prev["value"]:
            add(label, "current", (cur["value"] - prev["value"]) / abs(prev["value"]) * 100,
                f"({name}_current - {name}_previous) / |{name}_previous| * 100", [(name, "current"), (name, "previous")])
    return out


def cagr(first: float, last: float, years: int) -> float | None:
    """Compound annual growth rate in percent between two positive values `years` apart."""
    if years < 1 or first is None or last is None or first <= 0 or last <= 0:
        return None
    return ((last / first) ** (1.0 / years) - 1) * 100
