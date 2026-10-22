# Source Generated with Decompyle++
# File: DAT_v2_ui.pyc (Python 3.12)

'''
DAT_v2_ui.py
------------
Tkinter UI for the SQL-based Duplicate Audit Tool (v2).

Same look & feel as the previous tool (DAT_25052026/DAT_ui.py), with:
    - the click-through history detail popup: double-click any result row
      (or select + "View History Match") to see the CURRENT record side by
      side with the MATCHED HISTORY record(s)
    - NO cloud / API configuration — the engine is fully offline
    - persistent SQL history cache (Settings > Reset History Cache)
    - "Why was this flagged?" — every flagged row carries a human-readable
      Match_Reason, shown in the table and in the detail popup
    - Settings > Preview Column Roles shows how the auto-classifier
      interpreted the selected columns (identifier / amount / date / ...)

Run:  python DAT_v2_ui.py
'''
import os
import ast
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from matplotlib.pyplot import pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from dat_v2_process import DuplicateAuditProcessor

class DuplicateAuditApp:
    '''Tkinter front-end for the v2 audit tool.'''
    VIEW_COL_NAME = 'View_History_Match'
    TABS = [
        ('Exact Matches', 'Exact_match'),
        ('Potential Duplicates', 'Potential_duplicate'),
        ('New Entries', 'New_entry')]
    
    def __init__(self, root):
        self.root = root
        self.root.title('Duplicate Audit Tool v2 (offline / SQL)')
        self.root.geometry('1280x860')
        self.processor = DuplicateAuditProcessor(status_callback = self._on_status, progress_callback = self._on_progress)
        self._treeview_row_map = { }
        self.create_menu()
        self.create_frames()
        self.setup_data_upload_frame()
        self.setup_column_selection_frame()
        self.setup_process_frame()
        self.setup_results_frame()
        self.setup_status_bar()

    
    def create_menu(self):
        menubar = tk.Menu(self.root)
        settings_menu = tk.Menu(menubar, tearoff = False)
        settings_menu.add_command(label = 'Preview Column Roles...', command = self.preview_column_roles)
        settings_menu.add_separator()
        settings_menu.add_command(label = 'Reset History Cache (SQL)', command = self.reset_history_cache)
        menubar.add_cascade(label = 'Settings', menu = settings_menu)
        help_menu = tk.Menu(menubar, tearoff = False)
        help_menu.add_command(label = 'About', command = self._show_about)
        menubar.add_cascade(label = 'Help', menu = help_menu)
        self.root.config(menu = menubar)

    
    def _show_about(self):
        messagebox.showinfo('About', 'Duplicate Audit Tool v2\n\nFully offline duplicate-payment detection:\n  - SQL multi-pass blocking (persistent history cache)\n  - canonical + fuzzy invoice-number forensics\n  - audit test battery T1-T6 with explainable reasons\n\nNo cloud, no API keys, no embeddings.\n© 2026')

    
    def preview_column_roles(self):
        text = self.processor.preview_column_roles()
        win = tk.Toplevel(self.root)
        win.title('Column Classification Preview')
        win.geometry('640x420')
        win.transient(self.root)
        txt = tk.Text(win, wrap = 'none', font = ('Consolas', 9))
        txt.insert('1.0', text)
        txt.config(state = 'disabled')
        txt.pack(fill = tk.BOTH, expand = True, padx = 8, pady = 8)
        ttk.Button(win, text = 'Close', command = win.destroy).pack(pady = 6)

    
    def reset_history_cache(self):
        if not messagebox.askyesno('Confirm', 'Clear the persistent SQL history cache?\n\nThe next run will re-normalize the history file.'):
            return None
        
        try:
            self.processor.clear_cache()
            messagebox.showinfo('Done', 'History cache cleared.')
            return None
        except Exception:
            exc = None
            messagebox.showerror('Error', f'''Failed to clear cache: {exc}''')
            exc = None
            del exc
            return None
            exc = None
            del exc


    
    def create_frames(self):
        self.upload_frame = ttk.LabelFrame(self.root, text = 'Data Upload')
        self.upload_frame.pack(fill = tk.X, padx = 10, pady = 5)
        self.column_frame = ttk.LabelFrame(self.root, text = 'Column Selection')
        self.column_frame.pack(fill = tk.X, padx = 10, pady = 5)
        self.process_frame = ttk.LabelFrame(self.root, text = 'Process Controls')
        self.process_frame.pack(fill = tk.X, padx = 10, pady = 5)
        self.results_frame = ttk.LabelFrame(self.root, text = 'Results')
        self.results_frame.pack(fill = tk.BOTH, expand = True, padx = 10, pady = 5)
        self.status_frame = ttk.Frame(self.root)
        self.status_frame.pack(fill = tk.X, side = tk.BOTTOM, padx = 10, pady = 5)

    
    def setup_data_upload_frame(self):
        ttk.Label(self.upload_frame, text = 'History Data:').grid(row = 0, column = 0, padx = 5, pady = 5, sticky = 'w')
        self.history_path_var = tk.StringVar()
        ttk.Entry(self.upload_frame, textvariable = self.history_path_var, width = 50).grid(row = 0, column = 1, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Browse', command = self.browse_history_file).grid(row = 0, column = 2, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Load', command = self.load_history_data).grid(row = 0, column = 3, padx = 5, pady = 5)
        ttk.Label(self.upload_frame, text = 'Current Data:').grid(row = 1, column = 0, padx = 5, pady = 5, sticky = 'w')
        self.current_path_var = tk.StringVar()
        ttk.Entry(self.upload_frame, textvariable = self.current_path_var, width = 50).grid(row = 1, column = 1, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Browse', command = self.browse_current_file).grid(row = 1, column = 2, padx = 5, pady = 5)
        ttk.Button(self.upload_frame, text = 'Load', command = self.load_current_data).grid(row = 1, column = 3, padx = 5, pady = 5)

    
    def setup_column_selection_frame(self):
        select_frame = ttk.Frame(self.column_frame)
        select_frame.pack(fill = tk.BOTH, expand = True, padx = 5, pady = 5)
        ttk.Label(select_frame, text = 'Select columns for matching:').pack(anchor = tk.W, padx = 5, pady = 2)
        lb_frame = ttk.Frame(select_frame)
        lb_frame.pack(fill = tk.BOTH, expand = True, padx = 5, pady = 5)
        ysb = ttk.Scrollbar(lb_frame, orient = tk.VERTICAL)
        xsb = ttk.Scrollbar(lb_frame, orient = tk.HORIZONTAL)
        self.column_listbox = tk.Listbox(lb_frame, selectmode = tk.MULTIPLE, exportselection = False, yscrollcommand = ysb.set, xscrollcommand = xsb.set, height = 6, width = 40)
        ysb.config(command = self.column_listbox.yview)
        xsb.config(command = self.column_listbox.xview)
        ysb.pack(side = tk.RIGHT, fill = tk.Y)
        xsb.pack(side = tk.BOTTOM, fill = tk.X)
        self.column_listbox.pack(side = tk.LEFT, fill = tk.BOTH, expand = True)
        btn_frame = ttk.Frame(self.column_frame)
        btn_frame.pack(fill = tk.X, padx = 5, pady = 5)
        ttk.Button(btn_frame, text = 'Select All', width = 10, command = self.select_all_columns).pack(side = tk.LEFT, padx = 3)
        ttk.Button(btn_frame, text = 'Deselect All', width = 10, command = self.deselect_all_columns).pack(side = tk.LEFT, padx = 3)
        ttk.Button(btn_frame, text = 'Save Selection', width = 12, command = self.save_column_selection).pack(side = tk.LEFT, padx = 3)
        ttk.Button(btn_frame, text = 'Preview Roles', width = 12, command = self.preview_column_roles).pack(side = tk.LEFT, padx = 3)

    
    def setup_process_frame(self):
        ttk.Button(self.process_frame, text = 'Run Audit', command = self.process_data).grid(row = 0, column = 0, padx = 5, pady = 5)
        ttk.Button(self.process_frame, text = 'Save Results', command = self.save_results).grid(row = 0, column = 1, padx = 5, pady = 5)
        ttk.Button(self.process_frame, text = 'Update History', command = self.update_history).grid(row = 0, column = 2, padx = 5, pady = 5)
        ttk.Button(self.process_frame, text = 'Reset History Cache', command = self.reset_history_cache).grid(row = 0, column = 3, padx = 5, pady = 5)
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(self.process_frame, variable = self.progress_var, maximum = 100)
        self.progress_bar.grid(row = 1, column = 0, columnspan = 4, padx = 5, pady = 5, sticky = 'we')
        for c in range(4):
            self.process_frame.columnconfigure(c, weight = 1)

    
    def setup_results_frame(self):
        self.results_notebook = ttk.Notebook(self.results_frame)
        self.results_notebook.pack(fill = tk.BOTH, expand = True)
        self.summary_tab = ttk.Frame(self.results_notebook)
        self.results_notebook.add(self.summary_tab, text = 'Summary')
        (self.fig, self.ax) = plt.subplots(figsize = (5, 4))
        self.canvas = FigureCanvasTkAgg(self.fig, master = self.summary_tab)
        self.canvas.get_tk_widget().pack(fill = tk.BOTH, expand = True)
        for label, match_type in self.TABS:
            tab = ttk.Frame(self.results_notebook)
            self.results_notebook.add(tab, text = label)
            self.setup_treeview(tab, match_type)

    
    def setup_treeview(self, parent, match_type):
        pass
    # WARNING: Decompyle incomplete

    
    def setup_status_bar(self):
        self.status_var = tk.StringVar(value = 'Ready (offline mode — no API needed)')
        ttk.Label(self.status_frame, textvariable = self.status_var, relief = tk.SUNKEN, anchor = tk.W).pack(fill = tk.X)

    
    def _on_status(self = None, message = None):
        pass
    # WARNING: Decompyle incomplete

    
    def _on_progress(self = None, value = None):
        pass
    # WARNING: Decompyle incomplete

    
    def update_status(self = None, message = None):
        self._on_status(message)

    
    def browse_history_file(self):
        filename = filedialog.askopenfilename(title = 'Select History Data File', filetypes = (('Excel files', '*.xlsx;*.xls'), ('CSV files', '*.csv'), ('All files', '*.*')))
        if filename:
            self.history_path_var.set(filename)
            return None

    
    def browse_current_file(self):
        filename = filedialog.askopenfilename(title = 'Select Current Data File', filetypes = (('Excel files', '*.xlsx;*.xls'), ('CSV files', '*.csv'), ('All files', '*.*')))
        if filename:
            self.current_path_var.set(filename)
            return None

    
    def load_history_data(self):
        path = self.history_path_var.get()
        if not path:
            messagebox.showerror('Error', 'Please select a history data file')
            return None
        
        try:
            self.processor.load_history_data(path)
            self.update_column_selection()
            return None
        except Exception:
            exc = None
            self.update_status(f'''Error loading history data: {exc}''')
            messagebox.showerror('Error', f'''Failed to load history data: {exc}''')
            exc = None
            del exc
            return None
            exc = None
            del exc


    
    def load_current_data(self):
        path = self.current_path_var.get()
        if not path:
            messagebox.showerror('Error', 'Please select a current data file')
            return None
        
        try:
            self.processor.load_current_data(path)
            self.update_column_selection()
            return None
        except Exception:
            exc = None
            self.update_status(f'''Error loading current data: {exc}''')
            messagebox.showerror('Error', f'''Failed to load current data: {exc}''')
            exc = None
            del exc
            return None
            exc = None
            del exc


    
    def update_column_selection(self):
        self.column_listbox.delete(0, tk.END)
        if not self.processor.both_files_loaded():
            self.column_listbox.insert(tk.END, '(load BOTH history and current files to choose columns)')
            self.column_listbox.itemconfig(0, foreground = 'gray')
            return None
        columns = self.processor.get_available_columns()
        if not columns:
            self.column_listbox.insert(tk.END, '(no columns common to both sheets — check the files)')
            self.column_listbox.itemconfig(0, foreground = 'red')
            self.update_status('No columns are shared between the two files.')
            return None
        for col in columns:
            self.column_listbox.insert(tk.END, col)
    # WARNING: Decompyle incomplete

    
    def select_all_columns(self):
        if not self.processor.both_files_loaded():
            return None
        self.column_listbox.select_set(0, tk.END)

    
    def deselect_all_columns(self):
        self.column_listbox.selection_clear(0, tk.END)

    
    def save_column_selection(self):
        sel = self.column_listbox.curselection()
        if not sel:
            messagebox.showwarning('Warning', 'No columns selected')
            return None
        available = set(self.processor.get_available_columns())
    # WARNING: Decompyle incomplete

    
    def process_data(self):
        pass
    # WARNING: Decompyle incomplete

    
    def _process_data_thread(self):
        
        try:
            self.processor.process_data()
            self.root.after(0, self.update_results_display)
            return None
        except Exception:
            exc = None
            self.update_status(f'''Error processing data: {exc}''')
            self.root.after(0, (lambda e = (exc,): messagebox.showerror('Error', f'''Failed to process data: {e}''')))
            exc = None
            del exc
            return None
            exc = None
            del exc


    
    def update_results_display(self):
        result_df = self.processor.result_df
    # WARNING: Decompyle incomplete

    
    def update_summary_visualization(self):
        pass
    # WARNING: Decompyle incomplete

    _parse_history_indices = (lambda value: pass# WARNING: Decompyle incomplete
)()
    
    def _on_treeview_double_click(self, event):
        self._show_history_for_selection(event.widget)

    
    def _show_history_for_selection(self, treeview):
        selection = treeview.selection()
        if not selection:
            messagebox.showinfo('No selection', 'Please select a row first.')
            return None
        item_id = selection[0]
        row_map = self._treeview_row_map.get(id(treeview), { })
        result_idx = row_map.get(item_id)
    # WARNING: Decompyle incomplete

    
    def _open_history_detail_window(self, current_row, history_indices):
        win = tk.Toplevel(self.root)
        win.title('Duplicate Detail — current vs history')
        win.geometry('1150x640')
        win.transient(self.root)
        info = ttk.Frame(win)
        info.pack(fill = tk.X, padx = 10, pady = 8)
        status = str(current_row.get('Match_Status', ''))
    # WARNING: Decompyle incomplete

    _row_to_display_dict = (lambda row: internal = {
'Top_K_Scores',
'Top_K_Indices',
'Matching_History_Index'}out = { }# WARNING: Decompyle incomplete
)()
    
    def _render_record_table(self, parent, record_dict):
        frame = ttk.Frame(parent)
        frame.pack(fill = tk.BOTH, expand = True, padx = 4, pady = 4)
        vsb = ttk.Scrollbar(frame, orient = 'vertical')
        hsb = ttk.Scrollbar(frame, orient = 'horizontal')
        tv = ttk.Treeview(frame, columns = ('field', 'value'), show = 'headings', yscrollcommand = vsb.set, xscrollcommand = hsb.set)
        tv.heading('field', text = 'Field')
        tv.heading('value', text = 'Value')
        tv.column('field', width = 180, anchor = 'w', stretch = False)
        tv.column('value', width = 400, anchor = 'w')
        vsb.config(command = tv.yview)
        hsb.config(command = tv.xview)
        vsb.pack(side = tk.RIGHT, fill = tk.Y)
        hsb.pack(side = tk.BOTTOM, fill = tk.X)
        tv.pack(fill = tk.BOTH, expand = True)
        tv.tag_configure('hdr', background = '#F0F0F0', font = ('TkDefaultFont', 9, 'bold'))
        for k, v in record_dict.items():
            tag = 'hdr' if k == '_history_index' else ''
            label = 'History Index' if k == '_history_index' else k
            tv.insert('', tk.END, values = (label, str(v)), tags = (tag,) if tag else ())

    
    def save_results(self):
        pass
    # WARNING: Decompyle incomplete

    
    def update_history(self):
        pass
    # WARNING: Decompyle incomplete


if __name__ == '__main__':
    root = tk.Tk()
    app = DuplicateAuditApp(root)
    root.mainloop()
    return None
