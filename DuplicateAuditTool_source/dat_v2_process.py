# Source Generated with Decompyle++
# File: dat_v2_process.pyc (Python 3.12)

'''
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
'''
import os
import sys
import logging
from typing import Callable, Dict, List, Optional, Any, Tuple
import pandas as pd
from audit_engine import SQLAuditEngine
from column_classifier import classify_columns, infer_roles, describe
logger = logging.getLogger(__name__)

def _default_db_path():
    '''Location of the persistent history-cache SQLite DB.

    Running from source: keep it next to this module (convenient for dev/tests
    and unchanged behavior). Running as a frozen PyInstaller EXE: `__file__`
    points into a temporary extraction dir that is wiped on exit (and may be
    read-only), so the cache would never persist — instead use a stable,
    user-writable per-user data directory.
    '''
    if getattr(sys, 'frozen', False):
        if not os.environ.get('LOCALAPPDATA'):
            os.environ.get('LOCALAPPDATA')
            if not os.environ.get('APPDATA'):
                os.environ.get('APPDATA')
        base = os.path.expanduser('~')
        data_dir = os.path.join(base, 'DuplicateAuditTool')
        
        try:
            os.makedirs(data_dir, exist_ok = True)
            return os.path.join(data_dir, 'dat_v2_audit.db')
            return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dat_v2_audit.db')
        except OSError:
            data_dir = os.path.dirname(os.path.abspath(sys.executable))
            continue


DEFAULT_DB = _default_db_path()

class DuplicateAuditProcessor:
    '''Drop-in style replacement for the old DeduplicationProcessor.'''
    
    def __init__(self = None, db_path = None, status_callback = None, progress_callback = (DEFAULT_DB, None, None)):
        self.db_path = db_path
        self._status_cb = status_callback
        self._progress_cb = progress_callback
        self.engine = SQLAuditEngine(db_path = db_path, status_callback = status_callback, progress_callback = progress_callback)
        self.history_df = None
        self.current_df = None
        self.result_df = None
        self.key_columns = []
        self.history_path = None

    
    def _status(self = None, msg = None):
        logger.info(msg)
        if self._status_cb:
            
            try:
                self._status_cb(msg)
                return None
                return None
            except Exception:
                return None


    _read_dataframe = (lambda file_path = None: if file_path.lower().endswith('.csv'):
pd.read_csv(file_path)None.read_excel(file_path))()
    
    def load_history_data(self = None, file_path = None):
        self._status('Loading history data...')
        self.history_df = self._read_dataframe(file_path)
        self.history_path = file_path
        self._status(f'''History data loaded: {len(self.history_df)} records''')
        return self.history_df

    
    def load_current_data(self = None, file_path = None):
        self._status('Loading current data...')
        self.current_df = self._read_dataframe(file_path)
        self._status(f'''Current data loaded: {len(self.current_df)} records''')
        return self.current_df

    
    def get_available_columns(self = None):
        '''Columns available for matching.

        Only the columns PRESENT IN BOTH the history AND the current sheet are
        returned (the engine can only match on shared columns). An empty list
        is returned until BOTH files are loaded, so the UI shows selectable
        columns only after both uploads.
        '''
        pass
    # WARNING: Decompyle incomplete

    
    def both_files_loaded(self = None):
        if self.history_df is not None:
            self.history_df is not None
        return self.current_df is not None

    
    def set_key_columns(self = None, columns = None):
        self.key_columns = list(columns)

    
    def preview_column_roles(self = None):
        pass
    # WARNING: Decompyle incomplete

    
    def process_data(self = None):
        pass
    # WARNING: Decompyle incomplete

    
    def get_match_counts(self = None):
        '''Return (Exact_match, Potential_duplicate, New_entry) counts.'''
        pass
    # WARNING: Decompyle incomplete

    
    def get_results_by_status(self = None, status = None):
        pass
    # WARNING: Decompyle incomplete

    
    def get_history_record(self = None, idx = None):
        pass
    # WARNING: Decompyle incomplete

    
    def get_history_records(self = None, indices = None):
        out = []
        if not indices:
            indices
    # WARNING: Decompyle incomplete

    
    def save_results(self = None, save_dir = None, base_name = None):
        pass
    # WARNING: Decompyle incomplete

    
    def build_updated_history(self = None):
        pass
    # WARNING: Decompyle incomplete

    write_dataframe = (lambda df = None, file_path = None: if file_path.lower().endswith('.csv'):
df.to_csv(file_path, index = False)Nonedf.to_excel(file_path, index = False))()
    
    def clear_cache(self = None):
        '''Clear the persistent history cache in the SQLite DB.'''
        self.engine.reset_history_cache()

    
    def delete_embeddings_for_file(self = None, _file_path = None):
        self.clear_cache()


