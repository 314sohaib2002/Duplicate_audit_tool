"""
run_audit_checks.py
-------------------
Runs the three Duplicate Audit Tool checks on the structured_data files:

    1. ISP Not Posted  (current)  vs  ISP Posting (history)
    2. ISP Not Posted  (current)  vs  Posted PRP  (history)
    3. ISP Posting     (current)  vs  Posted PRP  (history)

Only the key columns below are used. For each check a key column is used only
if it exists in BOTH files (column names are matched case-insensitively); a
column missing from either side is skipped and the check runs on the rest.

Usage:  python run_audit_checks.py [output_dir]
"""
import os
import sys
import logging

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'DuplicateAuditTool_source'))

import pandas as pd
from dat_v2_process import DuplicateAuditProcessor

DATA = os.path.join(HERE, 'DATA', 'structured_data')
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'DATA', 'results_rerun')

NOT_POSTED = os.path.join(DATA, 'ISP Not Posted invoice (G323 & G212).xlsx')
ISP_POSTING = os.path.join(DATA, "ISP Posting (G323 & G212 - 1st May '26 to 13th Oct '26).xlsx")
POSTED_PRP = os.path.join(DATA, "Posted PRP Nov '25 to Apr '2 6.xlsx")

KEY_COLUMNS = ['Vendor code', 'Vendor name', 'Reference',
               'Document Date', 'Amount in doc. curr.']
# The G323 ledger calls the vendor code "Account" (its values are the same
# vendor codes used by the Not Posted file).
ALIASES = {'account': 'Vendor code'}

CASES = [
    ('1_ISPNotPosted_vs_ISPPosting', 'ISP Not Posted', 'ISP Posting'),
    ('2_ISPNotPosted_vs_PostedPRP', 'ISP Not Posted', 'Posted PRP'),
    ('3_ISPPosting_vs_PostedPRP', 'ISP Posting', 'Posted PRP'),
]


def standardize(df: pd.DataFrame) -> pd.DataFrame:
    """Rename key columns to their standard spelling (case-insensitive)."""
    by_lower = {k.lower(): k for k in KEY_COLUMNS}
    by_lower.update(ALIASES)
    rename = {}
    taken = set(df.columns)
    for c in df.columns:
        std = by_lower.get(str(c).strip().lower())
        if std and c != std and std not in taken:
            rename[c] = std
            taken.add(std)
    df = df.rename(columns=rename)
    # The not-posted ledger names its amount differently. Keep the source
    # column in the output while providing the shared name for matching.
    if 'Amount in doc. curr.' not in df.columns and 'Gross Invoice Amount' in df.columns:
        df = df.copy()
        df['Amount in doc. curr.'] = df['Gross Invoice Amount']
    return df


HIST_DETAIL = ['Source Sheet', 'Source Row', 'Vendor code', 'Vendor name', 'Reference',
               'Document Number', 'Document Date', 'Amount in doc. curr.']


def add_history_details(result: pd.DataFrame, hist: pd.DataFrame) -> pd.DataFrame:
    """Append the best-matching history record (with its Excel row) to each result row."""
    cols = [c for c in HIST_DETAIL if c in hist.columns]
    idx = result['Matching_History_Index'].map(lambda v: v[0] if len(v) else None)
    detail = pd.DataFrame(index=result.index)
    for c in cols:
        label = 'HIST ' + ('Excel Row' if c == 'Source Row' else c)
        detail[label] = [hist[c].iloc[int(i)] if pd.notna(i) else None for i in idx]
    return pd.concat([result, detail], axis=1)


def load_all() -> dict:
    not_posted = standardize(pd.read_excel(NOT_POSTED))
    not_posted.insert(0, 'Source Row', not_posted.index + 2)
    sheets = pd.read_excel(ISP_POSTING, sheet_name=None)
    parts = []
    for name, df in sheets.items():
        df = standardize(df)
        df.insert(0, 'Source Row', df.index + 2)      # Excel row in that sheet
        df.insert(0, 'Source Sheet', name)
        parts.append(df)
    isp_posting = pd.concat(parts, ignore_index=True)
    prp = standardize(pd.read_excel(POSTED_PRP))
    prp.insert(0, 'Source Row', prp.index + 2)
    return {'ISP Not Posted': not_posted, 'ISP Posting': isp_posting, 'Posted PRP': prp}


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    frames = load_all()
    for name, df in frames.items():
        present = [c for c in KEY_COLUMNS if c in df.columns]
        print(f'{name}: {len(df)} rows; key columns present: {present}')
    os.makedirs(OUT, exist_ok=True)
    summary = []
    for folder, cur_name, hist_name in CASES:
        cur, hist = frames[cur_name], frames[hist_name]
        cols = [c for c in KEY_COLUMNS if c in cur.columns and c in hist.columns]
        skipped = [c for c in KEY_COLUMNS if c not in cols]
        print(f'\n=== {folder}: {cur_name} ({len(cur)}) vs {hist_name} ({len(hist)})')
        print(f'    columns used   : {cols}')
        print(f'    columns skipped: {skipped}')
        proc = DuplicateAuditProcessor(db_path=':memory:')
        proc.current_df, proc.history_df = cur, hist
        proc.set_key_columns(cols)
        proc.process_data()
        print(proc.preview_column_roles())
        exact, potential, new = proc.get_match_counts()
        print(f'    Exact_match={exact}  Potential_duplicate={potential}  New_entry={new}')
        out_dir = os.path.join(OUT, folder)
        os.makedirs(out_dir, exist_ok=True)
        proc.result_df = add_history_details(proc.result_df, hist)
        proc.save_results(out_dir)
        summary.append({'Case': folder, 'Current rows': len(cur), 'History rows': len(hist),
                        'Columns used': ', '.join(cols), 'Columns skipped': ', '.join(skipped),
                        'Exact_match': exact, 'Potential_duplicate': potential,
                        'New_entry': new})
    pd.DataFrame(summary).to_excel(os.path.join(OUT, 'summary.xlsx'), index=False)
    print(f'\nResults written to {OUT}')


if __name__ == '__main__':
    main()
