"""
convert_to_xlsx.py
------------------
Converts current_data.csv and historical_data.csv to .xlsx for loading into DuplicateAuditTool.exe.

Only the six audit columns are kept. Reference stays text (keeps leading zeros), External Value
becomes a number and Due becomes a real Excel date (dd/mm/yyyy), so the tool reads it as a date column.

Usage:  python convert_to_xlsx.py
Writes: DAT-pinewood/exe_test/current_data.xlsx, historical_data.xlsx
"""
import os
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'DAT-pinewood', 'merged')
OUT = os.path.join(HERE, 'DAT-pinewood', 'exe_test')
COLUMNS = ['Code', 'Name', 'Division', 'Reference', 'External Value', 'Due']

os.makedirs(OUT, exist_ok=True)
for name in ('current_data', 'historical_data'):
    df = pd.read_csv(os.path.join(SRC, f'{name}.csv'), dtype=str, keep_default_na=False, na_values=[''],
                     encoding='utf-8-sig')[COLUMNS]
    df['External Value'] = pd.to_numeric(df['External Value'].str.replace(',', ''), errors='raise')
    df['Due'] = pd.to_datetime(df['Due'], format='%d/%m/%Y', errors='raise')
    path = os.path.join(OUT, f'{name}.xlsx')
    with pd.ExcelWriter(path, datetime_format='dd/mm/yyyy') as xw:
        df.to_excel(xw, index=False)
    print(f'{len(df):>7,} rows -> {path}')
