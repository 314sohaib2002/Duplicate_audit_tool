from pathlib import Path
import pandas as pd

folder = Path(r"C:\Users\703397288\repos\DuplicateAuditTool\DAT-pinewood\merged")
src = folder / "merged_invoices_selected_columns.csv"

df = pd.read_csv(src, dtype=str, keep_default_na=False, encoding="utf-8-sig")

# Sortable period number, e.g. 2026-09 -> 202609
period = pd.to_numeric(df["Period Year"]) * 100 + pd.to_numeric(df["Period Month"])
latest = period.max()

current = df[period == latest]     # the latest period month
history = df[period < latest]      # every earlier period month

current.to_csv(folder / "current_data.csv", index=False, encoding="utf-8-sig")
history.to_csv(folder / "historical_data.csv", index=False, encoding="utf-8-sig")

print(f"Current period : {latest // 100}-{latest % 100:02d}")
print(f"current_data.csv    {len(current):>8,} rows")
print(f"historical_data.csv {len(history):>8,} rows  ({period[period < latest].min()} to {period[period < latest].max()})")
assert len(current) + len(history) == len(df)
