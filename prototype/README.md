# Duplicate Audit Tool HTML prototype

Open [index.html](index.html) directly in a modern browser. No server, build step, or network connection is needed.

The page starts with demo history and current records. Use **Run Audit** to replay the audit flow, open the result tabs, and double-click a row to compare it with a history record. **Browse** and **Load** also accept CSV files with headers; choose shared columns and click **Save Selection** before running an audit.

This is an interactive UI showcase. Its browser matching rules and in-memory cache are illustrative. CSV is used for browser downloads; the Python desktop tool provides Excel input and output, the complete audit rules, and the persistent SQLite cache.
