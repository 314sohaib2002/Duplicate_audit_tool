# Data_testing - sample data and accuracy test for the Duplicate Audit Tool

A realistic history + current pair, an answer key written by hand (by scenario, **before** the tool was
run), and a script that runs the tool exactly as the GUI does and scores it against the key.

## Files

| File | What it is |
|---|---|
| `history.xlsx` | 3,227 paid invoices, 42 suppliers, 3 company codes (585 SGD, 590 USD, 520 PHP), 2025-06-02 .. 2026-05-29 |
| `current.xlsx` | 534 incoming invoices to audit (the file you would load as "Current") |
| `ground_truth.xlsx` | `current.xlsx` + my label for every row (`Ground_truth`, `Scenario`, `Remarks`, source row in history, ...). Sheet 2 lists the scenarios |
| `dataset_qa.md` | Checks on the data itself (see below) |
| `results/accuracy_report.md` | The accuracy report: strict and non-strict mode, confusion matrices, every scenario, every miss |
| `results/accuracy_summary.xlsx`, `results/tool_output_*.xlsx` | Same numbers in Excel, and the tool's own output next to my label (`Tool_vs_truth`) |
| `results/seed_robustness.md` | Same scenario list rebuilt with 6 other random seeds |
| `demo_check/` | The same scoring script run on the client demo (`DuplicateAuditTool_ClientDemo`) and its answer key |
| `generate_sample_data.py`, `dt_*.py` | Data generator (deterministic, seed 20261222) |
| `run_accuracy_test.py`, `seed_check.py` | Scoring |

```
python generate_sample_data.py     # rewrites the three workbooks + dataset_qa.md
python run_accuracy_test.py        # runs strict and non-strict (the GUI default), writes results/
python seed_check.py               # about a minute
```

## The data

Same 12 columns as the client demo, including `Revesral_Indicator` and `Year_`; `Tax_Amount` is empty in
history (so the tool excludes it, as with the demo). History is sorted by vendor. Negative amounts are vendor
invoices (KR/RE), positive are credit memos / reversals (KG). Suppliers are fictional and behave like real ones:
13 busy suppliers with running invoice numbers (six numbering styles), 8 fixed monthly contracts, 4 utilities
with two accounts each, 2 weekly staffing suppliers, 5 annual subscriptions, a bank and a tax office that bill
with word-only references (`BANK CHARGES`, `GST PAYMENT`), construction progress claims, a caterer with a
standard price (864.00) repeated, 5 fixed-fee suppliers with random references, a multi-site annual contract.
As in the demo, the current batch also holds older invoice dates (a duplicate carries the original date).

## How the ground truth was made

- Every current row comes from a named scenario; the label follows from the scenario, assigned when the
  scenario was written, never changed after seeing the tool's output.
- **Exact** = the same supplier invoice posted again, nothing material different. **Potential** = a person should
  look (something differs: date, amount, vendor details, small change to the number). **New Entry** = a different
  invoice, including recurring bills that merely look similar.
- `Confidence`: **Clear**, or **Judgment call** (61 rows, e.g. gross-vs-net tax, split re-bill, unrelated payee,
  sign flip). `Category`: **Core**, or **Known limitation** (12 rows) = cases outside what the tool compares by design:
  a duplicate booked in another company code (company is treated as a separate ledger) and a copy inside the same
  batch (the batch is only compared with history).
- Where the client demo key labels the same situation differently I used my own judgement: e.g. a document-type
  switch (KR vs RE, same invoice) is **Exact** here, **Potential** in the demo key.
- `Expected_History_Row` = 0-based row of the source invoice in `history.xlsx` (+2 = Excel row).

### Scenarios (rows in brackets)

**Exact (49):** E01 interface double-post (12) - E02 lower-case re-entry (6) - E03 stray space / dot / bracket (6) -
E04 sign flipped (4, J) - E05 other document type (6, J) - E06 date or vendor name left blank (3+3, J) -
E07 vendor name case / full stops (6) - X02a identical copy inside the batch (3, KL).

**Potential (162):** same number, something else changed: P01 stale re-bill 2-3 months later (6) - P02 day/month
swapped (5) - P03 symbols injected (8) - P04 look-alike letter, O/0 I/l/1 (6) - P05 leading zeros (4) - P06 duplicate
vendor-master record (6) - P07 same name, new vendor ID (5) - P08 payee re-routed (3) - P09 vendor-name typo (6) -
P10 small fee added (6) - P11 amount rounded (5) - P12 amount digits transposed (5) - P13 gross vs net tax (5, J) -
P14 currency switch at converted amount (5). Number slightly different: P15 year in number rolled (5, J) - P16 OCR
look-alike (8) - P17 digits transposed (6) - P18 digit doubled / dropped (6) - P19 prefix / suffix added (6) - P28 two
keying errors (6). Weaker evidence: P20 typo + amount within 5% (6) - P21 typo + amount changed (5, J) - P22 split
re-bill (6, J) - P23 same vendor/date/amount, new number (8, J) - P24 unrelated payee, near-identical number (3, J) -
P25 unrelated payee, same number, amount close (3, J) - P26 word-only reference + 1 char, same amount (4, J) - P27 same
vendor and exact amount, new number, a few days later (6, J). Outside the design: X01 other company code (6, KL) -
X02b tweaked copy inside the batch (3, KL).

**New Entry (323):** N01 next invoice in the supplier's own sequence (174) - N02 first invoices of new suppliers (40) -
N03 fixed monthly contract (8) - N04 weekly timesheet, same amount (8) - N05 utility, next month (8) - N06 annual
renewal 12 months later (5) - N07 legitimate REV reversal (6) - N08 same amount as another supplier by coincidence
(10) - N09 standard price repeated (6) - N10 word-only reference reused monthly (4) - N11 same number as an unrelated
supplier (8) - N12 fixed-fee supplier (6) - N13 same supplier and day, different amount (6) - N14 blank date / vendor
name (3+3) - N15 credit memos (6) - N16 word reference + 1 char, other amount (4) - N17 annual contract rolling into the
new year (4) - N18 different supplier sharing one brand word (4) - N19 first copy of an in-batch pair (6) -
N20 construction progress claims (4).

(J = judgment-call label, KL = known limitation.)

## Data checks (`dataset_qa.md`, all pass)

Independent of the tool's answers: every planted duplicate really has the relationship its scenario claims (same
number / near number / amount within x% / other vendor ...); no source history row is used twice; no "New Entry"
repeats a history invoice of the same supplier or with the same amount (except the deliberate word-only references);
no New row shares vendor + date + amount with a history row; identical rows inside the batch exist only in the planted
pairs; different suppliers share a name cluster only in the 4 planted look-alike pairs. The checks passed for the
default seed and 6 other seeds.

## Results (details: `results/accuracy_report.md`)

Agreement with my key, 534 rows. The app now starts with strict mode off, so the right-hand column is what users get by
default (this benchmark was first written when strict was on):

| | Strict mode (box ticked) | Non-strict (GUI default) |
|---|---|---|
| All rows | **84.6%** (95% CI 81.3-87.5) | **93.4%** (91.0-95.2) |
| Core rows (excl. 12 known limitations) | 86.6% | 95.6% |
| Clear-label rows only | 91.5% | 93.9% |
| Core and Clear | 93.9% | 96.3% |
| Real duplicates found (Exact + Potential, 211) | 131 = 62.1% | 193 = 91.5% |
| False alarms on genuinely new invoices (323) | 2 = 0.6% | 17 = 5.3% |
| Exact: precision / recall | 100% / 93.9% | 100% / 93.9% |
| Potential: precision / recall | 97.7% / 52.5% | 89.6% / 90.7% |
| Flag points at the right history row | 131 of 131 | 193 of 193 |
| Seeds 101-606 (same scenarios, other random draws) | 84.3-85.4% | 92.1-93.1% |

What stands out:

1. **Exact is solid**: no false Exact, 46 of 49 found; the 3 missed are copies inside the same batch.
2. **Strict mode is quiet but misses a lot**: no false alarms on 214 ordinary new invoices (2 in the 109 look-alike
   patterns), but it finds 62% of duplicates. It drops duplicates whose amount changed by more than 1% (fees, rounding,
   transposed amount digits, gross vs net, currency switch), the weaker-evidence rules (T4-T7: typo + amount change,
   split re-bill, same vendor/date/amount with a new number, unrelated payee, word-only references), and near-numbers with
   a different date, a prefix, or two typos.
3. **Non-strict finds 91.5% but raises 17 false alarms**, all from recurring billing that looks like a re-bill:
   utility bills (3), annual renewals (4), standard-price repeats (3), word-only references (4), word reference +1 (1),
   contract year roll-over (2). None on ordinary new invoices.
4. **Blind spots in both modes**: same vendor + exact amount + new number on a different day (P27, 0 of 6); other company
   code (0 of 6); copies inside the batch (0 of 6).
5. In strict mode the word-only reference `ACCT FEE` (same amount every month) is flagged as a re-submission - a false
   alarm that strict mode cannot avoid, because amount and reference are both identical.

The same script on the client demo key (`demo_check/`): 83.6% strict, 91.8% non-strict. `DEMO_SCRIPT.md` says 113 of 116
planted duplicates were caught on its red-team set; on the demo files in this repo (also 116 duplicates) the current code
flags 105 in non-strict mode. I cannot confirm both are the same files, but the gap equals the 8 cross-company-code
cases, which fall outside the company scope (with the scope switched off they are flagged, as Exact).

## Read this before quoting the numbers

- This is a **synthetic benchmark written with knowledge of the tool's rules** and of common AP-duplicate patterns. It
  tells you how the tool behaves on these patterns, not how it will perform on your ledger.
- The ground truth is **my judgement**; 61 rows are judgement calls. A second reviewer could differ on them.
- The scenario mix drives the accuracy. This sample is 40% duplicates; a real ledger is nearly all new invoices, so the
  *share of flags that are real* will be much lower than here (illustrated in the report) even though the
  false-alarm rate stays similar. The 95% intervals and the seed check cover sampling noise only.
- A first run (before P27 and P28 existed) scored 87.0% strict / 93.6% non-strict and found every in-scope Potential in
  non-strict mode, so those two scenarios, which go beyond the tool's rules, were added and the data regenerated. No label
  was changed to fit the tool's output.
