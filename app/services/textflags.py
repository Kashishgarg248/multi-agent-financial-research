"""Text red flags: phrases that auditors and companies use when something is wrong.
Patterns are deliberately strict (headings and unambiguous sentences) because ordinary audit-report boilerplate
mentions 'going concern', 'fraud' and 'opinion' on every report. Each hit keeps its page and verbatim line."""
import re

RULES = [
    ("auditor_opinion", "high", r"^(?:basis for )?(?:qualified|adverse) opinion\b",
     "The auditor's report has a qualified or adverse opinion section."),
    ("auditor_opinion", "high", r"^(?:basis for )?disclaimer of opinion\b|\bwe do not express an opinion on the\b",
     "The auditor did not express an opinion on the financial statements."),
    ("auditor_opinion", "high", r"except for the effects? of the matters? described in the basis for qualified opinion",
     "The audit opinion is qualified ('except for' wording)."),
    ("going_concern", "high", r"^material uncertainty related to going concern\b",
     "The auditor reports a material uncertainty related to going concern."),
    ("going_concern", "high", r"substantial doubt about (?:the company[’']?s|its|our) ability to continue as a going concern",
     "The text states substantial doubt about the company's ability to continue as a going concern."),
    ("emphasis_of_matter", "low", r"^emphasis of matter\b",
     "The auditor's report includes an Emphasis of Matter paragraph (not a qualification, but worth reading)."),
    ("restatement", "medium", r"restate(?:d|ment) of (?:previously issued|prior period|the comparative|the financial statements)|prior[- ]period errors?",
     "The company restated earlier figures or corrected prior-period errors."),
    ("regulatory_action", "medium", r"\bshow[- ]cause notice\b|\bforensic audit\b|search and seizure|enforcement directorate",
     "The report mentions a regulatory or investigative action."),
]
_COMPILED = [(c, s, re.compile(p, re.I), d) for c, s, p, d in RULES]


def scan(pages: dict[int, str]) -> list[dict]:
    out, seen = [], set()
    for pno in sorted(pages):
        for line in (l.strip() for l in pages[pno].split("\n")):
            if not line or len(line) > 400:
                continue
            for cat, sev, rx, desc in _COMPILED:
                if rx.search(line) and (cat, pno) not in seen:
                    seen.add((cat, pno))
                    out.append({"category": cat, "severity": sev, "description": desc, "page": pno, "quote": line})
    return out
