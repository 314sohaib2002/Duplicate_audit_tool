"""
dat_v2_process.py
-----------------
UI-facing processor for the SQL-based Duplicate Audit Tool (v2).

Mirrors the public surface of the old `dat_process.DeduplicationProcessor`
so the Tkinter UI can be wired with minimal changes — but everything runs
OFFLINE on the SQLAuditEngine:

    - no Azure/OpenAI, no API keys, no embeddings
    - persistent SQLite cache for the normalized HISTORY table
      (re-running against the same history file skips re-normalization)
    - results carry Audit_Tier + human-readable Match_Reason
"""
import os
import sys
import logging
import threading
from typing import Callable, Dict, List, Optional, Any, Tuple
import pandas as pd
from audit_engine import SQLAuditEngine
from column_classifier import classify_columns, infer_roles, describe

logger = logging.getLogger(__name__)


def _default_db_path() -> str:
    """Location of the persistent history-cache SQLite DB.

    Running from source: keep it next to this module (convenient for dev/tests
    and unchanged behavior). Running as a frozen PyInstaller EXE: `__file__`
    points into a temporary extraction dir that is wiped on exit (and may be
    read-only), so the cache would never persist — instead use a stable,
    user-writable per-user data directory.
    """
    if getattr(sys, 'frozen', False):
        base = (os.environ.get('LOCALAPPDATA')
                or os.environ.get('APPDATA')
                or os.path.expanduser('~'))
        data_dir = os.path.join(base, 'DuplicateAuditTool')
        try:
            os.makedirs(data_dir, exist_ok=True)
        except OSError:
            data_dir = os.path.dirname(os.path.abspath(sys.executable))
        return os.path.join(data_dir, 'dat_v2_audit.db')
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dat_v2_audit.db')


DEFAULT_DB = _default_db_path()


class DuplicateAuditProcessor:
    """Drop-in style replacement for the old DeduplicationProcessor."""

    def __init__(self, db_path: str = DEFAULT_DB,
                 status_callback: Optional[Callable[[str], None]] = None,
                 progress_callback: Optional[Callable[[float], None]] = None,
                 strict: bool = False,
                 cancel_event: Optional[threading.Event] = None):
        self.db_path = db_path
        self._status_cb = status_callback
        self._progress_cb = progress_callback
        self.engine = SQLAuditEngine(
            db_path=db_path,
            status_callback=status_callback,
            progress_callback=progress_callback,
            strict=strict,
            cancel_event=cancel_event,
        )
        self.history_df = None
        self.current_df = None
        self.result_df = None
        self.key_columns = []
        self.history_path = None

    def _status(self, msg: str) -> None:
        logger.info(msg)
        if self._status_cb:
            try:
                self._status_cb(msg)
            except Exception:
                pass

    @staticmethod
    def _read_dataframe(file_path: str) -> pd.DataFrame:
        lower = file_path.lower()
        if lower.endswith('.csv'):
            return pd.read_csv(file_path)
        if lower.endswith('.xlsb'):
            # Binary Excel workbooks need the pyxlsb engine.
            return pd.read_excel(file_path, engine='pyxlsb')
        return pd.read_excel(file_path)

    def load_history_data(self, file_path: str) -> pd.DataFrame:
        self._status('Loading history data...')
        self.history_df = self._read_dataframe(file_path)
        self.history_path = file_path
        self._status(f'History data loaded: {len(self.history_df)} records')
        return self.history_df

    def load_current_data(self, file_path: str) -> pd.DataFrame:
        self._status('Loading current data...')
        self.current_df = self._read_dataframe(file_path)
        self._status(f'Current data loaded: {len(self.current_df)} records')
        return self.current_df

    def get_available_columns(self) -> List[str]:
        """Columns available for matching.

        Only the columns PRESENT IN BOTH the history AND the current sheet are
        returned (the engine can only match on shared columns). An empty list
        is returned until BOTH files are loaded, so the UI shows selectable
        columns only after both uploads.
        """
        if self.history_df is None or self.current_df is None:
            return []
        hist_cols = list(self.history_df.columns)
        cur_cols = set(self.current_df.columns)
        return [c for c in hist_cols if c in cur_cols]

    def both_files_loaded(self) -> bool:
        return self.history_df is not None and self.current_df is not None

    def set_key_columns(self, columns: List[str]) -> None:
        self.key_columns = list(columns)

    def set_strict(self, strict: bool) -> None:
        """Strict mode drops the weak near-match verdicts (fewer false positives)."""
        self.engine.strict = bool(strict)

    def preview_column_roles(self) -> str:
        if self.history_df is None:
            return 'Load history data first.'
        cols = self.key_columns or [c for c in self.history_df.columns]
        profiles = classify_columns(self.history_df, cols)
        roles = infer_roles(profiles)
        return describe(profiles, roles)

    def process_data(self) -> pd.DataFrame:
        if self.history_df is None:
            raise ValueError('History data is not loaded')
        if self.current_df is None:
            raise ValueError('Current data is not loaded')
        if not self.key_columns:
            raise ValueError('Key columns are not selected')
        self.engine.load(
            self.history_df,
            self.current_df,
            columns=self.key_columns,
            history_path=self.history_path,
        )
        self.result_df = self.engine.run()
        return self.result_df

    def get_match_counts(self) -> Tuple[int, int, int]:
        """Return (Exact_match, Potential_duplicate, New_entry) counts."""
        if self.result_df is None:
            return (0, 0, 0)
        s = self.result_df['Match_Status']
        return (
            int((s == 'Exact_match').sum()),
            int((s == 'Potential_duplicate').sum()),
            int((s == 'New_entry').sum()),
        )

    def get_results_by_status(self, status: str) -> pd.DataFrame:
        if self.result_df is None:
            return pd.DataFrame()
        return self.result_df[self.result_df['Match_Status'] == status]

    def get_history_record(self, idx: int) -> Optional[Dict[str, Any]]:
        if self.history_df is None:
            return None
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            return None
        if idx < 0 or idx >= len(self.history_df):
            return None
        row = self.history_df.iloc[idx]
        return {
            str(c): ('' if pd.isna(row[c]) else row[c])
            for c in self.history_df.columns
        }

    def get_history_records(self, indices: List[int]) -> List[Dict[str, Any]]:
        out = []
        for i in indices or []:
            rec = self.get_history_record(i)
            if rec is None:
                continue
            out.append({'_history_index': int(i), **rec})
        return out

    def save_results(self, save_dir: str, base_name: str = 'audit_results') -> None:
        if self.result_df is None:
            raise ValueError('No results to save')
        base = os.path.join(save_dir, base_name)
        self.result_df.to_excel(f'{base}_all.xlsx', index=False)
        for match_type in ('Exact_match', 'Potential_duplicate', 'New_entry'):
            sub = self.get_results_by_status(match_type)
            sub.to_excel(f'{base}_{match_type}.xlsx', index=False)
        self._status(f'Results saved to {save_dir}')

    def build_updated_history(self) -> pd.DataFrame:
        if self.result_df is None or self.history_df is None:
            raise ValueError('No results or history data available')
        new_entries = self.get_results_by_status('New_entry')
        if new_entries.empty:
            return self.history_df.copy()
        drop_cols = [
            'Match_Status',
            'Similarity_Score',
            'Matching_History_Index',
            'Top_K_Indices',
            'Top_K_Scores',
            'Match_Reason',
        ]
        new_entries = new_entries.drop(drop_cols, axis=1, errors='ignore')
        return pd.concat([self.history_df, new_entries], ignore_index=True)

    @staticmethod
    def write_dataframe(df: pd.DataFrame, file_path: str) -> None:
        if file_path.lower().endswith('.csv'):
            df.to_csv(file_path, index=False)
            return
        df.to_excel(file_path, index=False)

    def clear_cache(self) -> None:
        """Clear the persistent history cache in the SQLite DB."""
        self.engine.reset_history_cache()

    def delete_embeddings_for_file(self, _file_path: str) -> None:
        self.clear_cache()
