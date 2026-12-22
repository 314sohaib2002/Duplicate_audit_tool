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
import re
import sys
import getpass
import logging
import threading
from datetime import datetime
from typing import Callable, Dict, Iterable, List, Optional, Any, Tuple
import pandas as pd
from audit_engine import SQLAuditEngine
from column_classifier import classify_columns, infer_roles, describe

logger = logging.getLogger(__name__)

# File-name stamp: sortable and safe on Windows (no ':' or spaces).
TIMESTAMP_FORMAT = '%Y-%m-%d_%H-%M-%S'
_UPDATED_SUFFIX_RE = re.compile(r'_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_updated$')


def timestamp_now(now: Optional[datetime] = None) -> str:
    """Local date and time as e.g. 2026-12-22_14-35-09."""
    return (now or datetime.now()).strftime(TIMESTAMP_FORMAT)


def updated_history_filename(history_path: Optional[str], timestamp: str) -> str:
    """Name for the updated history file: <original name>_<date>_<time>_updated.<ext>.

    Keeps CSV as CSV; every Excel flavour is written as .xlsx (the old .xls /
    .xlsb formats cannot be written). A stamp left by a previous update is
    replaced, so names do not grow longer on every round.
    """
    base = os.path.basename(history_path or '') or 'history'
    stem, ext = os.path.splitext(base)
    stem = _UPDATED_SUFFIX_RE.sub('', stem) or 'history'
    ext = '.csv' if ext.lower() == '.csv' else '.xlsx'
    return f'{stem}_{timestamp}_updated{ext}'


def unique_path(path: str) -> str:
    """`path` itself if free, otherwise path with _2, _3 ... so nothing is overwritten."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f'{stem}_{n}{ext}'):
        n += 1
    return f'{stem}_{n}{ext}'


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

    def save_results(self, save_dir: str, base_name: str = 'audit_results') -> List[str]:
        """Write the four result workbooks; returns the file paths written."""
        if self.result_df is None:
            raise ValueError('No results to save')
        base = os.path.join(save_dir, base_name)
        written = [f'{base}_all.xlsx']
        self.result_df.to_excel(written[0], index=False)
        for match_type in ('Exact_match', 'Potential_duplicate', 'New_entry'):
            sub = self.get_results_by_status(match_type)
            written.append(f'{base}_{match_type}.xlsx')
            sub.to_excel(written[-1], index=False)
        self._status(f'Results saved to {save_dir}')
        return written

    # Audit columns that describe the match, not the record itself.
    _AUDIT_COLUMNS = [
        'Match_Status',
        'Similarity_Score',
        'Matching_History_Index',
        'Top_K_Indices',
        'Top_K_Scores',
        'Match_Reason',
    ]

    def potential_duplicate_indices(self) -> List[int]:
        """Result-row ids (result_df index labels) of every Potential_duplicate."""
        return [int(i) for i in self.get_results_by_status('Potential_duplicate').index]

    def build_updated_history(self, include_potential: Optional[Iterable[int]] = None) -> pd.DataFrame:
        """History plus every New_entry row plus the chosen Potential_duplicate rows.

        `include_potential` holds result-row ids (result_df index labels) of
        potential duplicates the reviewer ticked as "not a duplicate - add it".
        Ids that are not potential duplicates are ignored, so an exact match
        can never be added by mistake. Added rows keep the order of the
        current file.
        """
        if self.result_df is None or self.history_df is None:
            raise ValueError('No results or history data available')
        status = self.result_df['Match_Status']
        keep = status == 'New_entry'
        if include_potential is not None:
            chosen = {int(i) for i in include_potential}
            keep = keep | ((status == 'Potential_duplicate') & self.result_df.index.isin(chosen))
        additions = self.result_df[keep]
        if additions.empty:
            return self.history_df.copy()
        additions = additions.drop(self._AUDIT_COLUMNS, axis=1, errors='ignore')
        return pd.concat([self.history_df, additions], ignore_index=True)

    def build_review_log(self, added_potential: Optional[Iterable[int]] = None,
                         reviewed_at: Optional[datetime] = None,
                         reviewed_by: Optional[str] = None) -> pd.DataFrame:
        """One row per potential duplicate with the reviewer's decision (audit trail)."""
        if self.result_df is None:
            raise ValueError('No results available')
        added = {int(i) for i in (added_potential or [])}
        log = self.get_results_by_status('Potential_duplicate').copy()
        log = log.drop(['Top_K_Indices', 'Top_K_Scores'], axis=1, errors='ignore')
        log['Reviewer_Decision'] = [
            'Added to history' if int(i) in added else 'Disregarded' for i in log.index]
        log['Reviewed_At'] = (reviewed_at or datetime.now()).strftime('%Y-%m-%d %H:%M:%S')
        if reviewed_by is None:
            try:
                reviewed_by = getpass.getuser()
            except Exception:
                reviewed_by = ''
        log['Reviewed_By'] = reviewed_by
        return log.reset_index(drop=True)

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
