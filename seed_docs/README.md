# Seed documents (FY2025: year ended 31 March 2025)

**Quickest:** `python -m scripts.fetch_seed` downloads all four (use `--statements-only` for the smaller files). The app then loads them by itself the next time it starts (`python run.py`). Or download by hand:

Download these PDFs into this folder using the exact file names below, then run `python -m scripts.ingest_seed`.
All links are on the companies' own sites (found via search; open each once to confirm it still works, because companies move files).
Pick ONE option per company. All four have a 31 March year end, so the Comparison Agent sees the same period for every company.

| Save as | Company | Option A: full integrated annual report (best: has auditor's report and MD&A) | Option B: financial statements only (smaller) |
|---|---|---|---|
| `infosys_ar_2025.pdf` | Infosys | https://www.infosys.com/investors/reports-filings/annual-report/annual/documents/infosys-ar-25.pdf | https://www.infosys.com/investors/reports-filings/annual-report/annual/documents/2024-25/consolidated.pdf (auditor's report + consolidated statements) |
| `tcs_ar_2025.pdf` | TCS | https://www.tcs.com/content/dam/tcs/investor-relations/financial-statements/2024-25/ar/annual-report-2024-2025.pdf | https://www.tcs.com/content/dam/tcs/investor-relations/financial-statements/2024-25/q4/IND%20AS/Consolidated.pdf (the audited consolidated statements; checked against the real file: balance sheet, profit and loss and cash flow, two year columns) |
| `reliance_ar_2025.pdf` | Reliance Industries | https://www.ril.com/reports/RIL-Integrated-Annual-Report-2024-25.pdf | https://www.ril.com/ar2024-25/pdf/Consolidated-Financial-Statements.pdf (auditor's report + consolidated statements) |
| `wipro_ar_2025.pdf` | Wipro | https://www.wipro.com/content/dam/nexus/en/investor/annual-reports/2024-2025/Integrated-annual-report-2024-25.pdf | https://www.wipro.com/content/dam/nexus/en/investor/annual-reports/2024-2025/20-f-fy24-25.pdf (Form 20-F, IFRS) |

Annual-report pages if a link moves: [Infosys](https://www.infosys.com/investors/reports-filings/annual-report/annual-reports/ar-2024-25.html),
[TCS](https://www.tcs.com/investor-relations/financial-statements), [Reliance](https://www.ril.com/ar2024-25/index.html),
[Wipro](https://www.wipro.com/investors/annual-reports/). Make sure it is **Wipro Limited**, not Wipro Enterprises (a different company).

## Notes
- The upload limit is 50 MB (`max_upload_mb` in `app/config.py`). Full integrated reports are 400 to 520 pages; if one is refused, use its Option B.
- Peer groups for comparison: Infosys, TCS and Wipro are IT-services peers (like for like). Reliance is a conglomerate (energy, retail, telecom),
  so it is a useful outlier but not a fair peer on margins or leverage.
- Wipro reports its consolidated statements under IFRS in rupees with an extra US-dollar "convenience translation" column, and its report also
  holds standalone Ind AS statements. Expect the Extraction Agent to flag some figures as low confidence there; check them against the PDF.
- Units differ (Infosys, TCS, Reliance in crore; Wipro in millions). The Comparison Agent converts these on a common scale.
- Banks report deposits and advances instead of ordinary debt and current assets, so the ratio and red-flag logic suits non-financial companies better.

## Sanity anchors (from the companies' own reports; compare with what the Extraction Agent reads)
| Company | Figure | Value |
|---|---|---|
| Infosys | Revenue FY2025 / FY2024 | 1,62,990 / 1,53,670 (Rs crore) |
| TCS | Consolidated revenue FY2025 / FY2024 | 2,55,324 / 2,40,893 (Rs crore) |
| Reliance | Gross debt at 31 Mar 2025; capex FY2025 | 3,47,530; 1,31,107 (Rs crore, from its management discussion) |
| Wipro | (read from the PDF) | |

Company-defined figures (for example Infosys's 21.1% operating margin, or Reliance's gross debt) may legitimately differ from the agent's
own calculation, because the agent builds ratios from the statement lines and says how.

## After loading the seed documents
`python -m scripts.ingest_seed` runs all three agents on each PDF (the app also does this by itself at start-up). To measure accuracy and
source faithfulness, copy `ground_truth.example.txt` to `ground_truth.txt`, fill in the true values from the PDFs
(`python -m scripts.validate_seed --template` prints a template), then run `python -m scripts.validate_seed`.
