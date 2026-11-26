"""
build_final_results.py
----------------------
Final Exact / Potential / New-entry split of CURRENT vs HISTORY, after reviewing the Duplicate
Audit Tool output with review_audit_results.py.

    Exact_match          the tool's exact duplicates (same supplier, reference, amount and due date)
    Potential_duplicate  the tool's potential duplicates that survive review:
                           - same reference + amount (supplier code / due date / invoice date differs), or
                           - reference differs only by a typo or an added prefix/suffix, same amount + invoice date
    New_entry            everything else, including tool-flagged rows rejected on review
                         (consecutive invoice numbers, recurring charges, reused references ...)

Every row keeps the tool's own status/reason and a review note, so nothing is silently dropped.

Usage:  python build_final_results.py
Writes: DAT-pinewood/final_results/
"""
import os
import pandas as pd

import review_audit_results as rv

OUT = os.path.join(rv.B, 'final_results')
BASE = ['Current CSV Row', 'Division', 'Code', 'Name', 'Reference', 'External Value', 'Due']
MATCH = ['Txn No', 'Invoice Date', 'Outstanding', 'Status',
         'HIST CSV Row', 'HIST Code', 'HIST Name', 'HIST Reference', 'HIST Amount', 'HIST Due',
         'HIST Txn No', 'HIST Invoice Date', 'HIST Period', 'HIST Outstanding', 'HIST Status',
         'Already credited?']
TRACE = ['Tool_Status', 'Tool_Reason', 'Review_Note']


def final_status(r) -> str:
    if r['Match_Status'] == 'Exact_match':
        return 'Exact_match'
    return 'Potential_duplicate' if r['Verdict'][0] in '123' else 'New_entry'


def final_reason(r) -> str:
    h = f"history txn {r['HIST Txn No']}"
    if r['Final_Status'] == 'Exact_match':
        return f"Same supplier, reference, amount and due date as {h}"
    if r['Final_Status'] != 'Potential_duplicate':
        return 'No duplicate found'
    if r['Verdict'][0] == '3':
        return (f"Reference differs from {h} only by a typo/prefix/suffix ('{r['Reference']}' vs "
                f"'{r['HIST Reference']}'); same supplier, amount and invoice date")
    diffs = []
    if not r['Same supplier code']:
        diffs.append(f"supplier account ({r['Code']} {r['Name']} vs {r['HIST Code']} {r['HIST Name']})")
    if r['Due'] != r['HIST Due']: diffs.append(f"due date ({r['Due']} vs {r['HIST Due']})")
    if r['Invoice Date'] != r['HIST Invoice Date']: diffs.append(f"invoice date ({r['Invoice Date']} vs {r['HIST Invoice Date']})")
    if not r['Same amount']: diffs.append(f"amount ({r['Amount']} vs {r['HIST Amount']})")
    return (f"Same reference as {h}, amount " + ('identical' if r['Same amount'] else 'within 1%')
            + (' but ' + ', '.join(diffs) + ' differ' if diffs else ''))


def main() -> None:
    a, cur, hist, inv, crd = rv.load_inputs()
    res = rv.classify_flagged(a, cur, hist, inv, crd)
    res['Final_Status'] = res.apply(final_status, axis=1)
    res['Final_Reason'] = res.apply(final_reason, axis=1)

    out = cur[['Division', 'Code', 'Name', 'Reference', 'External Value', 'Due']].copy()
    out.insert(0, 'Current CSV Row', out.index + 2)
    flagged = res.set_index('Current CSV Row')
    out = out.join(flagged[['Final_Status', 'Final_Reason'] + MATCH[:-1] + ['Already credited?', 'Match_Status',
                                                                           'Tool reason', 'Verdict']],
                   on='Current CSV Row', rsuffix='_f')
    out['Final_Status'] = out['Final_Status'].fillna('New_entry')
    out['Final_Reason'] = out['Final_Reason'].fillna('No duplicate found')
    out['Tool_Status'] = out['Match_Status'].fillna('New_entry')
    out['Tool_Reason'] = out['Tool reason'].fillna('no duplicate signature found')
    rejected = (out['Final_Status'] == 'New_entry') & (out['Tool_Status'] != 'New_entry')
    out['Review_Note'] = ''
    out.loc[rejected, 'Review_Note'] = 'Flagged by the tool but rejected on review: ' + out.loc[rejected, 'Verdict'].str[2:]
    # a rejected row is a New_entry: do not show the history row it was (wrongly) paired with
    for c in MATCH:
        out.loc[out['Final_Status'] == 'New_entry', c] = None
    out = out[BASE + ['Final_Status', 'Final_Reason'] + MATCH + TRACE]

    os.makedirs(OUT, exist_ok=True)
    out.to_excel(os.path.join(OUT, 'final_results_all.xlsx'), index=False)
    for status in ('Exact_match', 'Potential_duplicate', 'New_entry'):
        sub = out[out['Final_Status'] == status]
        keep = [c for c in out.columns if not (status == 'New_entry' and c in MATCH + ['Final_Reason'])]
        sub[keep].to_excel(os.path.join(OUT, f'final_{status}.xlsx'), index=False)

    counts = out['Final_Status'].value_counts()
    by_div = out.pivot_table(index='Division', columns='Final_Status', values='Code', aggfunc='size', fill_value=0)
    recon = pd.crosstab(out['Tool_Status'], out['Final_Status'], margins=True, margins_name='Total')
    summary = pd.DataFrame([{'Current rows': len(cur), 'History rows': len(hist),
                             **{s: int(counts.get(s, 0)) for s in ('Exact_match', 'Potential_duplicate', 'New_entry')}}])
    with pd.ExcelWriter(os.path.join(OUT, 'summary.xlsx')) as xw:
        summary.to_excel(xw, sheet_name='Summary', index=False)
        by_div.reset_index().to_excel(xw, sheet_name='By division', index=False)
        recon.reset_index().to_excel(xw, sheet_name='Tool vs final', index=False)
    print(summary.to_string(index=False)); print('\nBy division:'); print(by_div.to_string())
    print('\nTool status (rows) vs final status (columns):'); print(recon.to_string())
    print(f'\nWritten to {OUT}')


if __name__ == '__main__':
    main()
