"""
run_audit_current_vs_history.py
-------------------------------
Runs the Duplicate Audit Tool (SQLAuditEngine) on the pinewood purchase-ledger data:

    current  = DAT-pinewood/merged/current_data.csv      (latest period)
    history  = DAT-pinewood/merged/historical_data.csv   (all earlier periods)

Key columns: Code, Name, Division, Reference, External Value, Due

Division is used for matching by running the tool once per Division: a current row
is only compared with history rows of the SAME Division (the engine has no Division
role of its own, and supplier codes are not unique across divisions).

The tool's automatic role detection mistakes "Code" for the vendor name and finds no
date (the column is called "Due"), so the roles are passed explicitly through the
engine's own `role_overrides` argument. The UI does the same auto-detection.

With --strict the run uses StrictSQLAuditEngine (strict_engine.py), which drops the engine's
weak verdicts (reused references, consecutive invoice numbers, recurring amounts). Rows that
remain keep the engine's own Match_Status and Match_Reason.

Usage:  python run_audit_current_vs_history.py [--strict] [output_dir]
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'DuplicateAuditTool_source'))

import pandas as pd
from dat_v2_process import DuplicateAuditProcessor
from column_classifier import describe

STRICT = '--strict' in sys.argv
ARGS = [a for a in sys.argv[1:] if not a.startswith('--')]
DATA = os.path.join(HERE, 'DAT-pinewood', 'merged')
OUT = ARGS[0] if ARGS else os.path.join(HERE, 'DAT-pinewood', 'audit_results_strict' if STRICT else 'audit_results')
CURRENT = os.path.join(DATA, 'current_data.csv')
HISTORY = os.path.join(DATA, 'historical_data.csv')

COLUMNS = ['Code', 'Name', 'Division', 'Reference', 'External Value', 'Due']
ROLES = {'invoice_number': 'Reference', 'amount': 'External Value', 'date': 'Due',
         'vendor_id': 'Code', 'vendor_name': 'Name'}
HIST_DETAIL = ['Code', 'Name', 'Division', 'Reference', 'External Value', 'Due']


def load_csv(path: str) -> pd.DataFrame:
    # Read everything as text (keeps leading zeros in Reference); blanks become NaN.
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[''], encoding='utf-8-sig')
    # Due is dd/mm/yyyy. The engine parses dates month-first, which would silently
    # swap day and month for 01-12 days, so parse it here as day-first.
    df['Due'] = pd.to_datetime(df['Due'], format='%d/%m/%Y', errors='raise')
    return df[COLUMNS]     # Period Month / Period Year are not needed


def add_history_details(result: pd.DataFrame, hist: pd.DataFrame, hist_rows: pd.Index) -> pd.DataFrame:
    """Append the best-matching history record (and its CSV row number) to each result row."""
    idx = result['Matching_History_Index'].map(lambda v: v[0] if len(v) else None)
    detail = pd.DataFrame(index=result.index)
    detail['HIST CSV Row'] = [int(hist_rows[int(i)]) if pd.notna(i) else None for i in idx]
    for c in HIST_DETAIL:
        detail['HIST ' + c] = [hist[c].iloc[int(i)] if pd.notna(i) else None for i in idx]
    return pd.concat([result, detail], axis=1)


def audit_division(division: str, cur: pd.DataFrame, hist: pd.DataFrame, t0: float):
    """Run the tool for one Division. `cur` / `hist` keep their original file index."""
    cur_rows, hist_rows = cur.index + 2, hist.index + 2        # row numbers in the CSV files
    cur, hist = cur.reset_index(drop=True), hist.reset_index(drop=True)
    proc = DuplicateAuditProcessor(
        db_path=':memory:',
        status_callback=lambda m: print(f'[{time.time() - t0:7.1f}s] {division}: {m}', flush=True))
    if STRICT:
        from strict_engine import StrictSQLAuditEngine
        proc.engine = StrictSQLAuditEngine(db_path=':memory:', status_callback=proc._status_cb)
    proc.current_df, proc.history_df = cur, hist
    proc.set_key_columns(COLUMNS)
    proc.engine.load(hist, cur, columns=COLUMNS, role_overrides=ROLES)
    print(describe(proc.engine.profiles, proc.engine.roles), flush=True)
    proc.result_df = proc.engine.run()
    res = add_history_details(proc.result_df, hist, hist_rows)
    # The engine's history indexes are positions inside this Division's history; make them
    # positions in historical_data.csv (0-based, i.e. CSV row - 2) so they mean the same everywhere.
    for col in ('Matching_History_Index', 'Top_K_Indices'):
        res[col] = res[col].map(lambda idx: [int(hist_rows[i]) - 2 for i in idx])
    res.insert(0, 'Current CSV Row', cur_rows)
    return res


def main() -> None:
    cur, hist = load_csv(CURRENT), load_csv(HISTORY)
    print(f'current: {len(cur):,} rows   history: {len(hist):,} rows', flush=True)
    os.makedirs(OUT, exist_ok=True)

    t0 = time.time()
    parts = []
    for division in sorted(cur['Division'].unique()):
        c = cur[cur['Division'] == division]
        h = hist[hist['Division'] == division]
        print(f'\n=== {division}: current {len(c):,} vs history {len(h):,}', flush=True)
        parts.append(audit_division(division, c, h, t0))
    res = pd.concat(parts, ignore_index=True).sort_values('Current CSV Row', ignore_index=True)

    # Save with the processor's own writer: _all + one workbook per Match_Status.
    saver = DuplicateAuditProcessor(db_path=':memory:')
    saver.result_df = res
    saver.save_results(OUT)

    s = res['Match_Status']
    exact, potential, new = (int((s == k).sum()) for k in ('Exact_match', 'Potential_duplicate', 'New_entry'))
    print(f'\nExact_match={exact:,}  Potential_duplicate={potential:,}  New_entry={new:,}', flush=True)

    res['Test'] = res['Match_Reason'].str.extract(r'^(T\d\w*)', expand=False).fillna('-')
    by_test = res.groupby(['Match_Status', 'Test']).size().rename('Rows').reset_index()
    by_div = res.pivot_table(index='Division', columns='Match_Status', values='Code',
                             aggfunc='size', fill_value=0).reset_index()
    summary = pd.DataFrame([{
        'Current rows': len(cur), 'History rows': len(hist),
        'Columns': ', '.join(COLUMNS),
        'Roles used': ', '.join(f'{k}={v}' for k, v in ROLES.items()),
        'Matched within': 'same Division',
        'Exact_match': exact, 'Potential_duplicate': potential, 'New_entry': new}])
    with pd.ExcelWriter(os.path.join(OUT, 'summary.xlsx')) as xw:
        summary.to_excel(xw, sheet_name='Summary', index=False)
        by_test.to_excel(xw, sheet_name='By test', index=False)
        by_div.to_excel(xw, sheet_name='By division', index=False)
    print('\nBy test:\n' + by_test.to_string(index=False))
    print('\nBy division:\n' + by_div.to_string(index=False))
    print(f'\nResults written to {OUT}  (total {time.time() - t0:.0f}s)')


if __name__ == '__main__':
    main()
