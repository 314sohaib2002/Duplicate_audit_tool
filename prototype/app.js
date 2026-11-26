(function () {
  'use strict';

  const byId = function (id) { return document.getElementById(id); };
  const STATUS = {
    exact: 'Exact_match',
    potential: 'Potential_duplicate',
    new: 'New_entry'
  };
  const TABS = ['summary', 'exact', 'potential', 'new'];

  function record(invoice, vendorId, vendorName, amount, date, division, description) {
    return {
      Invoice_Number: invoice,
      Vendor_ID: vendorId,
      Vendor_Name: vendorName,
      Amount: amount,
      Invoice_Date: date,
      Division: division,
      Description: description
    };
  }

  const DEMO_HISTORY = [
    record('INV-2026-1042', 'V-001', 'Northstar Supplies', '1250.00', '2026-10-04', 'North', 'Office equipment'),
    record('INV-2026-1043', 'V-002', 'Blue Peak Logistics', '7820.00', '2026-10-05', 'South', 'Freight services'),
    record('INV-2026-1044', 'V-003', 'Cedar IT Services', '2499.00', '2026-10-08', 'North', 'Software renewal'),
    record('INV-2026-1045', 'V-004', 'Apex Facilities', '560.00', '2026-10-09', 'West', 'Maintenance'),
    record('INV-2026-1046', 'V-005', 'Orion Medical', '9320.00', '2026-10-10', 'East', 'Equipment'),
    record('INV-2026-1047', 'V-006', 'Greenline Energy', '4100.00', '2026-10-11', 'South', 'Monthly utilities')
  ];
  const DEMO_CURRENT = [
    record('INV-2026-1042', 'V-001', 'Northstar Supplies', '1250.00', '2026-10-04', 'North', 'Office equipment'),
    record('INV-2026-1043', 'V-002', 'Blue Peak Logistics', '7890.00', '2026-10-05', 'South', 'Freight services'),
    record('INV-2026-104A', 'V-003', 'Cedar IT Services', '2499.00', '2026-10-08', 'North', 'Software renewal'),
    record('INV-2026-1090', 'V-007', 'Summit Paper', '835.00', '2026-11-15', 'North', 'Stationery'),
    record('INV-2026-1046', 'V-005', 'Orion Medical', '9320.00', '2026-10-10', 'East', 'Equipment'),
    record('INV-2026-1091', 'V-008', 'Harbor Foods', '460.00', '2026-11-16', 'West', 'Catering'),
    record('INV-2026-1045', 'V-004', 'Apex Facilities', '560.00', '2026-10-18', 'West', 'Maintenance resubmission'),
    record('INV-2026-1200', 'V-006', 'Greenline Energy', '4340.00', '2026-11-18', 'South', 'November utilities')
  ];

  const state = {
    historyRows: [],
    currentRows: [],
    historyColumns: [],
    currentColumns: [],
    historyLabel: '',
    currentLabel: '',
    pendingHistoryFile: null,
    pendingCurrentFile: null,
    sharedColumns: [],
    selectedColumns: new Set(),
    keyColumns: [],
    results: [],
    strict: true,
    busy: false,
    demoMode: false,
    historyRevision: 0,
    historyCache: new Map(),
    selectedRows: { exact: null, potential: null, new: null },
    activeTab: 'summary',
    lastRunLabel: 'Awaiting audit'
  };

  function setStatus(message) {
    byId('statusText').textContent = message;
    byId('statusContext').textContent = state.demoMode ? 'Demo data' : 'CSV preview';
  }

  function notify(message, error) {
    const toast = document.createElement('div');
    toast.className = 'toast' + (error ? ' error' : '');
    toast.textContent = message;
    byId('toastHost').appendChild(toast);
    window.setTimeout(function () { toast.remove(); }, 4800);
  }

  function setProgress(value) {
    const pct = Math.max(0, Math.min(100, Number(value) || 0));
    byId('auditProgress').value = pct;
    byId('progressPercent').textContent = Math.round(pct) + '%';
  }

  function setBusy(busy) {
    state.busy = busy;
    [
      'runAuditButton', 'browseHistoryButton', 'browseCurrentButton',
      'loadHistoryButton', 'loadCurrentButton', 'loadDemoButton',
      'selectAllButton', 'deselectAllButton', 'saveSelectionButton'
    ].forEach(function (id) { byId(id).disabled = busy; });
  }

  function renderFileStates() {
    [
      ['history', 'historyPath', 'historyFileState'],
      ['current', 'currentPath', 'currentFileState']
    ].forEach(function (item) {
      const kind = item[0];
      const pending = state[kind === 'history' ? 'pendingHistoryFile' : 'pendingCurrentFile'];
      const rows = state[kind === 'history' ? 'historyRows' : 'currentRows'];
      const label = state[kind === 'history' ? 'historyLabel' : 'currentLabel'];
      const pathInput = byId(item[1]);
      const fileState = byId(item[2]);
      pathInput.value = pending ? pending.name : label;
      fileState.className = 'file-state';
      if (pending) {
        fileState.textContent = 'Selected · click Load';
        fileState.classList.add('pending');
      } else if (rows.length) {
        fileState.textContent = rows.length + ' rows loaded';
        fileState.classList.add('loaded');
      } else {
        fileState.textContent = 'Not loaded';
      }
    });
  }

  function refreshSharedColumns() {
    const current = new Set(state.currentColumns);
    state.sharedColumns = state.historyColumns.filter(function (name) { return current.has(name); });
    const shared = new Set(state.sharedColumns);
    state.selectedColumns = new Set(Array.from(state.selectedColumns).filter(function (name) { return shared.has(name); }));
    state.keyColumns = state.keyColumns.filter(function (name) { return shared.has(name); });
  }

  function renderColumns() {
    const list = byId('columnList');
    list.replaceChildren();
    const hasBoth = state.historyRows.length > 0 && state.currentRows.length > 0;
    byId('sharedColumnBadge').textContent = hasBoth ? state.sharedColumns.length + ' shared columns' : 'Load both files';
    if (!hasBoth || !state.sharedColumns.length) {
      const placeholder = document.createElement('div');
      placeholder.className = 'column-placeholder';
      placeholder.textContent = hasBoth
        ? 'No columns are shared between the two files. Check the CSV headers.'
        : 'Load both history and current files to choose columns.';
      list.appendChild(placeholder);
      byId('selectionState').textContent = hasBoth ? 'No shared columns' : 'No columns selected';
      return;
    }
    state.sharedColumns.forEach(function (name) {
      const label = document.createElement('label');
      label.className = 'column-item' + (state.selectedColumns.has(name) ? ' checked' : '');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.checked = state.selectedColumns.has(name);
      checkbox.setAttribute('aria-label', 'Use ' + name + ' for matching');
      checkbox.addEventListener('change', function () {
        if (checkbox.checked) state.selectedColumns.add(name);
        else state.selectedColumns.delete(name);
        label.classList.toggle('checked', checkbox.checked);
        renderSelectionState();
      });
      const text = document.createElement('span');
      text.textContent = name;
      label.append(checkbox, text);
      list.appendChild(label);
    });
    renderSelectionState();
  }

  function renderSelectionState() {
    const selected = state.selectedColumns.size;
    const saved = state.keyColumns.length;
    const same = selected === saved && state.keyColumns.every(function (name) { return state.selectedColumns.has(name); });
    byId('selectionState').textContent = !selected
      ? 'No columns selected'
      : same
        ? saved + ' matching columns saved'
        : selected + ' selected · save selection to use';
  }

  function chooseAllColumns(checked) {
    if (!state.sharedColumns.length) {
      notify('Load both files with shared columns first.', true);
      return;
    }
    state.selectedColumns = new Set(checked ? state.sharedColumns : []);
    renderColumns();
  }

  function saveColumnSelection() {
    if (!state.selectedColumns.size) {
      notify('Select at least one shared column first.', true);
      return;
    }
    state.keyColumns = state.sharedColumns.filter(function (name) { return state.selectedColumns.has(name); });
    renderSelectionState();
    setStatus('Selected ' + state.keyColumns.length + ' key columns for matching.');
    notify('Column selection saved.');
  }

  function loadDemoData() {
    state.historyRows = DEMO_HISTORY.map(function (row) { return Object.assign({}, row); });
    state.currentRows = DEMO_CURRENT.map(function (row) { return Object.assign({}, row); });
    state.historyColumns = Object.keys(DEMO_HISTORY[0]);
    state.currentColumns = Object.keys(DEMO_CURRENT[0]);
    state.historyLabel = 'sample_history.csv';
    state.currentLabel = 'sample_current.csv';
    state.pendingHistoryFile = null;
    state.pendingCurrentFile = null;
    state.demoMode = true;
    state.historyRevision += 1;
    state.historyCache.clear();
    state.strict = true;
    byId('strictMode').checked = true;
    refreshSharedColumns();
    state.selectedColumns = new Set(state.sharedColumns);
    state.keyColumns = state.sharedColumns.slice();
    state.results = calculateAudit().results;
    state.selectedRows = { exact: null, potential: null, new: null };
    state.lastRunLabel = 'Demo audit preview';
    renderFileStates();
    renderColumns();
    renderResults();
    setProgress(100);
    setStatus('Demo data loaded: ' + state.historyRows.length + ' history rows and ' + state.currentRows.length + ' current rows.');
    activateTab('summary');
  }

  function parseCsv(text) {
    const source = String(text || '').replace(/^\uFEFF/, '');
    const matrix = [];
    let row = [];
    let cell = '';
    let quoted = false;
    for (let i = 0; i < source.length; i += 1) {
      const char = source[i];
      if (quoted) {
        if (char === '"' && source[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else if (char === '"') {
          quoted = false;
        } else {
          cell += char;
        }
      } else if (char === '"') {
        quoted = true;
      } else if (char === ',') {
        row.push(cell);
        cell = '';
      } else if (char === '\r' || char === '\n') {
        if (char === '\r' && source[i + 1] === '\n') i += 1;
        row.push(cell);
        if (row.some(function (value) { return value.trim() !== ''; })) matrix.push(row);
        row = [];
        cell = '';
      } else {
        cell += char;
      }
    }
    if (quoted) throw new Error('The CSV file contains an unfinished quoted value.');
    if (cell !== '' || row.length) {
      row.push(cell);
      if (row.some(function (value) { return value.trim() !== ''; })) matrix.push(row);
    }
    if (matrix.length < 2) throw new Error('The CSV file needs a header and at least one data row.');
    const columns = matrix.shift().map(function (name) { return name.trim(); });
    if (columns.some(function (name) { return !name; })) throw new Error('Every CSV column needs a header.');
    if (new Set(columns).size !== columns.length) throw new Error('CSV column headers must be unique.');
    const rows = matrix.map(function (values) {
      const data = {};
      columns.forEach(function (name, index) { data[name] = values[index] === undefined ? '' : values[index]; });
      return data;
    });
    return { columns: columns, rows: rows };
  }

  async function loadCsvFile(kind) {
    if (state.busy) return;
    const pendingName = kind === 'history' ? 'pendingHistoryFile' : 'pendingCurrentFile';
    const file = state[pendingName];
    if (!file) {
      notify('Choose a ' + kind + ' CSV file with Browse first.', true);
      return;
    }
    if (!/\.csv$/i.test(file.name)) {
      notify('This HTML prototype reads CSV files. Use the Python app for Excel files.', true);
      return;
    }
    try {
      const parsed = parseCsv(await file.text());
      if (kind === 'history') {
        state.historyRows = parsed.rows;
        state.historyColumns = parsed.columns;
        state.historyLabel = file.name;
        state.historyRevision += 1;
        state.historyCache.clear();
      } else {
        state.currentRows = parsed.rows;
        state.currentColumns = parsed.columns;
        state.currentLabel = file.name;
      }
      state[pendingName] = null;
      state.demoMode = false;
      state.results = [];
      state.selectedRows = { exact: null, potential: null, new: null };
      state.lastRunLabel = 'Awaiting audit';
      refreshSharedColumns();
      renderFileStates();
      renderColumns();
      renderResults();
      setProgress(0);
      setStatus((kind === 'history' ? 'History' : 'Current') + ' data loaded: ' + parsed.rows.length + ' records.');
      notify(file.name + ' loaded.');
    } catch (error) {
      notify('Could not load CSV: ' + error.message, true);
      setStatus('Error loading ' + kind + ' data: ' + error.message);
    }
  }

  function displayValue(row, column) {
    return column ? String(row[column] === undefined || row[column] === null ? '' : row[column]) : '';
  }

  function inferRoles(columns) {
    const normalized = columns.map(function (name) {
      return { name: name, key: name.toLowerCase().replace(/[_-]+/g, ' ') };
    });
    function find(test, except) {
      const item = normalized.find(function (entry) { return entry.name !== except && test.test(entry.key); });
      return item ? item.name : null;
    }
    const vendorId = find(/(vendor|supplier|party|payee).*(id|code|number|no\b)/);
    const vendorName = find(/(vendor|supplier|party|payee).*(name|description)/, vendorId)
      || find(/\bname\b/, vendorId);
    const invoice = find(/invoice|reference|\bref\b|document|\bdoc\b|\bbill\b/, vendorId)
      || find(/(^|\s)(number|no)(\s|$)/, vendorId);
    const amount = find(/amount|\bamt\b|total|value|price|gross|net/);
    const date = find(/date|\bdt\b|\bday\b|due/);
    const scope = normalized.filter(function (entry) {
      return entry.name !== vendorId && /division|entity|company|branch|plant|site|region|business unit/.test(entry.key);
    }).map(function (entry) { return entry.name; });
    return {
      invoice: invoice,
      vendorId: vendorId || find(/^(code|account|acct)$/),
      vendorName: vendorName,
      amount: amount,
      date: date,
      scope: scope
    };
  }

  function canonicalId(value) {
    const normalized = String(value || '').trim().toLowerCase()
      .replace(/\.0+$/, '')
      .replace(/[^a-z0-9]/g, '')
      .replace(/[oil]/g, function (char) { return char === 'o' ? '0' : '1'; });
    return normalized.replace(/^0+(?=.)/, '');
  }

  function canonicalCode(value) {
    return String(value || '').trim().toLowerCase().replace(/[^a-z0-9]/g, '');
  }

  function canonicalName(value) {
    return String(value || '').trim().toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim().replace(/\s+/g, ' ');
  }

  function amountCents(value) {
    let text = String(value === undefined || value === null ? '' : value).trim();
    if (!text) return null;
    text = text.replace(/[,\s₹$£€]/g, '').replace(/^\((.*)\)$/, '-$1');
    const number = Number(text);
    return Number.isFinite(number) ? Math.round(Math.abs(number) * 100) : null;
  }

  function dateKey(value) {
    const text = String(value || '').trim();
    if (!text) return '';
    if (/^\d{4}-\d{2}-\d{2}/.test(text)) return text.slice(0, 10);
    const parsed = new Date(text);
    return Number.isNaN(parsed.getTime()) ? text.toLowerCase() : parsed.toISOString().slice(0, 10);
  }

  function normalizeRow(row, roles) {
    const invoiceRaw = displayValue(row, roles.invoice);
    return {
      invoice: canonicalId(invoiceRaw),
      invoiceBenign: invoiceRaw.toUpperCase().replace(/[ (),.]/g, ''),
      vendorId: canonicalCode(displayValue(row, roles.vendorId)),
      vendorName: canonicalName(displayValue(row, roles.vendorName)),
      amount: roles.amount ? amountCents(displayValue(row, roles.amount)) : null,
      date: dateKey(displayValue(row, roles.date)),
      scope: roles.scope.map(function (column) { return canonicalCode(displayValue(row, column)); }).join('|')
    };
  }

  function editDistance(a, b) {
    const rows = a.length + 1;
    const cols = b.length + 1;
    const grid = Array.from({ length: rows }, function () { return Array(cols).fill(0); });
    for (let i = 0; i < rows; i += 1) grid[i][0] = i;
    for (let j = 0; j < cols; j += 1) grid[0][j] = j;
    for (let i = 1; i < rows; i += 1) {
      for (let j = 1; j < cols; j += 1) {
        const cost = a[i - 1] === b[j - 1] ? 0 : 1;
        grid[i][j] = Math.min(
          grid[i - 1][j] + 1,
          grid[i][j - 1] + 1,
          grid[i - 1][j - 1] + cost
        );
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
          grid[i][j] = Math.min(grid[i][j], grid[i - 2][j - 2] + 1);
        }
      }
    }
    return grid[a.length][b.length];
  }

  function similarity(a, b) {
    if (!a || !b) return 0;
    return 1 - editDistance(a, b) / Math.max(a.length, b.length);
  }

  function sequentialInvoices(a, b) {
    const first = /^(.*?)(\d+)$/.exec(a);
    const second = /^(.*?)(\d+)$/.exec(b);
    return Boolean(first && second && first[1] === second[1]
      && Math.abs(Number(first[2]) - Number(second[2])) <= 5);
  }

  function classifyPair(current, history, roles) {
    if (current.scope !== history.scope || !current.invoice || !history.invoice) return null;
    const sameInvoice = current.invoice === history.invoice;
    const distance = sameInvoice ? 0 : editDistance(current.invoice, history.invoice);
    const invoiceSimilarity = 1 - distance / Math.max(current.invoice.length, history.invoice.length);
    const idsKnown = Boolean(current.vendorId && history.vendorId);
    const namesKnown = Boolean(current.vendorName && history.vendorName);
    const idEqual = idsKnown && current.vendorId === history.vendorId;
    const nameEqual = namesKnown && current.vendorName === history.vendorName;
    const nameSimilarity = namesKnown ? similarity(current.vendorName, history.vendorName) : 0;
    const vendorKnown = idsKnown || namesKnown;
    const vendorIdentical = (!idsKnown || idEqual) && (!namesKnown || nameEqual);
    const vendorOkay = !vendorKnown || idEqual || nameEqual || nameSimilarity >= 0.7;
    const hasAmount = Boolean(roles.amount);
    const amountKnown = current.amount !== null && history.amount !== null;
    const amountEqual = hasAmount ? amountKnown && current.amount === history.amount : true;
    const amountGap = amountKnown ? Math.abs(current.amount - history.amount) : Infinity;
    const amountBase = amountKnown ? Math.max(current.amount, history.amount, 1) : 1;
    const dateEqual = Boolean(current.date && history.date && current.date === history.date);
    const dateCompatible = !roles.date || !current.date || !history.date || dateEqual;
    const idLabel = roles.invoice || 'identifier';
    const amountLabel = roles.amount || 'amount';
    const vendorLabel = roles.vendorName || roles.vendorId || 'party';

    if (sameInvoice && current.invoiceBenign === history.invoiceBenign
      && amountEqual && vendorIdentical && dateCompatible) {
      return {
        status: STATUS.exact,
        score: 1,
        reason: 'T1: same ' + vendorLabel + ', identical ' + idLabel + ', identical ' + amountLabel
      };
    }

    if (sameInvoice && ((vendorKnown && vendorOkay) || (hasAmount && amountEqual))) {
      if (state.strict && hasAmount && (!amountKnown || amountGap > .01 * amountBase + 1)) return null;
      const changes = [];
      if (current.invoiceBenign !== history.invoiceBenign) changes.push('identifier formatting changed');
      if (hasAmount && !amountEqual) changes.push(amountLabel + ' changed');
      if (vendorKnown && !vendorIdentical) changes.push(vendorLabel + ' changed');
      if (roles.date && !dateCompatible) changes.push(roles.date + ' changed');
      return {
        status: STATUS.potential,
        score: .98,
        reason: 'T2: identical ' + idLabel + ' (canonical); ' + (changes.join(', ') || 'metadata changed')
      };
    }

    if (vendorKnown && vendorOkay && amountEqual && invoiceSimilarity >= .75) {
      if (state.strict && (distance > 1 || (roles.date && !dateEqual)
        || sequentialInvoices(current.invoice, history.invoice))) return null;
      return {
        status: STATUS.potential,
        score: Math.max(.8, .95 * invoiceSimilarity),
        reason: 'T3: ' + idLabel + ' near-identical (sim=' + invoiceSimilarity.toFixed(2)
          + ') + identical ' + amountLabel
      };
    }

    if (!state.strict && vendorKnown && vendorOkay && amountKnown && amountGap <= .05 * amountBase + 1
      && invoiceSimilarity >= .875 && !sequentialInvoices(current.invoice, history.invoice)) {
      return {
        status: STATUS.potential,
        score: Math.max(.8, .9 * invoiceSimilarity),
        reason: 'T4: ' + idLabel + ' near-identical (sim=' + invoiceSimilarity.toFixed(2)
          + ') + ' + amountLabel + ' within 5%'
      };
    }
    if (!state.strict && namesKnown && nameSimilarity >= .95
      && invoiceSimilarity >= .875 && !sequentialInvoices(current.invoice, history.invoice)) {
      return {
        status: STATUS.potential,
        score: Math.max(.8, .85 * invoiceSimilarity),
        reason: 'T5: ' + idLabel + ' near-identical, same ' + vendorLabel + ', ' + amountLabel + ' changed'
      };
    }
    if (!state.strict && vendorKnown && vendorOkay && amountEqual && dateEqual) {
      return {
        status: STATUS.potential,
        score: .8,
        reason: 'T6: same ' + vendorLabel + ', same date, identical ' + amountLabel
          + ', different ' + idLabel
      };
    }
    return null;
  }

  function indexKey(scope, value) {
    return scope + '\u001f' + String(value);
  }

  function addIndex(map, key, index) {
    if (!key) return;
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(index);
  }

  function indexHistory(rows) {
    const indexes = {
      invoice: new Map(),
      vendorId: new Map(),
      vendorName: new Map(),
      amount: new Map(),
      prefix: new Map()
    };
    rows.forEach(function (row, index) {
      if (row.invoice) {
        addIndex(indexes.invoice, indexKey(row.scope, row.invoice), index);
        addIndex(indexes.prefix, indexKey(row.scope, row.invoice.slice(0, 8)), index);
      }
      if (row.vendorId) addIndex(indexes.vendorId, indexKey(row.scope, row.vendorId), index);
      if (row.vendorName) addIndex(indexes.vendorName, indexKey(row.scope, row.vendorName), index);
      if (row.amount !== null) addIndex(indexes.amount, indexKey(row.scope, row.amount), index);
    });
    return indexes;
  }

  function getNormalizedHistory(roles) {
    const key = state.historyRevision + '|' + JSON.stringify(state.keyColumns);
    if (state.historyCache.has(key)) {
      return { data: state.historyCache.get(key), reused: true };
    }
    const rows = state.historyRows.map(function (row) { return normalizeRow(row, roles); });
    const data = { rows: rows, indexes: indexHistory(rows) };
    state.historyCache.set(key, data);
    return { data: data, reused: false };
  }

  function findCandidates(current, indexes) {
    const found = new Set();
    function collect(map, value) {
      if (value === null || value === '') return;
      const matches = map.get(indexKey(current.scope, value)) || [];
      matches.forEach(function (index) { found.add(index); });
    }
    collect(indexes.invoice, current.invoice);
    collect(indexes.prefix, current.invoice ? current.invoice.slice(0, 8) : '');
    collect(indexes.vendorId, current.vendorId);
    collect(indexes.vendorName, current.vendorName);
    collect(indexes.amount, current.amount);
    return Array.from(found);
  }

  function calculateAudit() {
    const roles = inferRoles(state.keyColumns);
    const cached = getNormalizedHistory(roles);
    let candidateCount = 0;
    const results = state.currentRows.map(function (raw, currentIndex) {
      const current = normalizeRow(raw, roles);
      const candidates = findCandidates(current, cached.data.indexes);
      candidateCount += candidates.length;
      const matches = [];
      candidates.forEach(function (historyIndex) {
        const verdict = classifyPair(current, cached.data.rows[historyIndex], roles);
        if (verdict) matches.push(Object.assign({ historyIndex: historyIndex }, verdict));
      });
      matches.sort(function (a, b) {
        const aRank = a.status === STATUS.exact ? 2 : 1;
        const bRank = b.status === STATUS.exact ? 2 : 1;
        return bRank - aRank || b.score - a.score;
      });
      const best = matches[0];
      return Object.assign({}, raw, {
        Match_Status: best ? best.status : STATUS.new,
        Similarity_Score: best ? Number(best.score.toFixed(4)) : 0,
        Match_Reason: best ? best.reason : 'no duplicate signature found',
        Matching_History_Index: best ? [best.historyIndex] : [],
        Top_K_Indices: matches.slice(0, 5).map(function (match) { return match.historyIndex; }),
        Top_K_Scores: matches.slice(0, 5).map(function (match) { return Number(match.score.toFixed(4)); }),
        _currentIndex: currentIndex
      });
    });
    return { results: results, roles: roles, cacheReused: cached.reused, candidateCount: candidateCount };
  }

  function pause(ms) {
    return new Promise(function (resolve) { window.setTimeout(resolve, ms); });
  }

  async function runAudit() {
    if (state.busy) return;
    if (!state.historyRows.length) return notify('Load history data first.', true);
    if (!state.currentRows.length) return notify('Load current data first.', true);
    if (!state.keyColumns.length) return notify('Select columns and click Save Selection first.', true);
    if (!state.sharedColumns.length) return notify('The files have no shared columns to match.', true);
    setBusy(true);
    try {
      setProgress(7);
      setStatus('Profiling selected columns...');
      await pause(180);
      setProgress(30);
      setStatus('Normalizing current and history records...');
      await pause(190);
      setProgress(58);
      setStatus('Finding and scoring candidate matches...');
      const audit = calculateAudit();
      await pause(250);
      state.results = audit.results;
      state.selectedRows = { exact: null, potential: null, new: null };
      state.lastRunLabel = state.demoMode ? 'Demo audit complete' : 'CSV preview audit complete';
      setProgress(86);
      renderResults();
      await pause(140);
      setProgress(100);
      const exact = countStatus(STATUS.exact);
      const potential = countStatus(STATUS.potential);
      const fresh = countStatus(STATUS.new);
      setStatus('Audit complete: ' + exact + ' exact, ' + potential + ' potential, ' + fresh
        + ' new · ' + audit.candidateCount + ' candidate pairs'
        + (audit.cacheReused ? ' · history cache reused.' : '.'));
      notify('Audit complete. Review the result tabs.');
      activateTab('summary');
    } catch (error) {
      setStatus('Audit failed: ' + error.message);
      notify('Audit failed: ' + error.message, true);
    } finally {
      setBusy(false);
    }
  }

  function countStatus(status) {
    return state.results.filter(function (row) { return row.Match_Status === status; }).length;
  }

  function renderSummary() {
    const total = state.results.length;
    const counts = [
      { key: 'exact', label: 'Exact matches', count: countStatus(STATUS.exact), color: '#2f9b78' },
      { key: 'potential', label: 'Potential duplicates', count: countStatus(STATUS.potential), color: '#e7953c' },
      { key: 'new', label: 'New entries', count: countStatus(STATUS.new), color: '#4b8fd1' }
    ];
    byId('summaryRunLabel').textContent = state.lastRunLabel;
    byId('totalRecords').textContent = total;
    counts.forEach(function (item) {
      const title = item.key[0].toUpperCase() + item.key.slice(1);
      byId(item.key + 'Summary').textContent = item.count;
      byId(item.key + 'Percent').textContent = total ? (item.count / total * 100).toFixed(1) + '%' : '0%';
      byId('tabCount' + title).textContent = item.count;
      byId('count' + title).textContent = item.count + (item.count === 1 ? ' record' : ' records');
    });
    const max = Math.max(1, counts[0].count, counts[1].count, counts[2].count);
    const chart = byId('chartBars');
    chart.replaceChildren();
    chart.setAttribute('aria-label', 'Exact matches ' + counts[0].count + ', potential duplicates '
      + counts[1].count + ', new entries ' + counts[2].count);
    counts.forEach(function (item) {
      const group = document.createElement('div');
      group.className = 'bar-group';
      const scale = document.createElement('div');
      scale.className = 'bar-scale';
      scale.style.setProperty('--bar-height', Math.max(4, Math.round(item.count / max * 168)) + 'px');
      scale.style.setProperty('--bar-color', item.color);
      const number = document.createElement('span');
      number.className = 'bar-number';
      number.textContent = item.count;
      const fill = document.createElement('div');
      fill.className = 'bar-fill';
      scale.append(number, fill);
      const label = document.createElement('span');
      label.className = 'bar-label';
      label.textContent = item.label;
      group.append(scale, label);
      chart.appendChild(group);
    });
  }

  function statusClass(status) {
    return status === STATUS.exact ? 'exact' : status === STATUS.potential ? 'potential' : 'new';
  }

  function statusPill(status) {
    const pill = document.createElement('span');
    pill.className = 'status-pill ' + statusClass(status);
    pill.textContent = status;
    return pill;
  }

  function renderTable(tab) {
    const tableId = tab === 'exact' ? 'tableExact' : tab === 'potential' ? 'tablePotential' : 'tableNew';
    const status = STATUS[tab];
    const table = byId(tableId);
    table.replaceChildren();
    const columns = ['View_History_Match', 'Match_Status', 'Similarity_Score', 'Match_Reason']
      .concat(state.currentColumns.filter(function (name) {
        return !['Match_Status', 'Similarity_Score', 'Match_Reason', 'View_History_Match'].includes(name);
      }));
    const thead = document.createElement('thead');
    const headerRow = document.createElement('tr');
    columns.forEach(function (name) {
      const th = document.createElement('th');
      th.scope = 'col';
      th.textContent = name === 'View_History_Match' ? 'View History Match' : name;
      headerRow.appendChild(th);
    });
    thead.appendChild(headerRow);
    table.appendChild(thead);
    const tbody = document.createElement('tbody');
    const rows = state.results.filter(function (row) { return row.Match_Status === status; });
    if (!rows.length) {
      const tr = document.createElement('tr');
      const td = document.createElement('td');
      td.className = 'empty-table';
      td.colSpan = columns.length;
      td.textContent = state.results.length
        ? 'No ' + (tab === 'new' ? 'new entries' : tab === 'exact' ? 'exact matches' : 'potential duplicates') + ' in this audit.'
        : 'Run an audit to see results here.';
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    rows.forEach(function (row) {
      const tr = document.createElement('tr');
      tr.tabIndex = 0;
      tr.dataset.currentIndex = String(row._currentIndex);
      tr.setAttribute('aria-selected', String(state.selectedRows[tab] === row._currentIndex));
      if (state.selectedRows[tab] === row._currentIndex) tr.classList.add('selected');
      tr.addEventListener('click', function () { selectResultRow(tab, row._currentIndex); });
      tr.addEventListener('dblclick', function () { openDetail(row._currentIndex); });
      tr.addEventListener('keydown', function (event) {
        if (event.key === 'Enter') openDetail(row._currentIndex);
        if (event.key === ' ') {
          event.preventDefault();
          selectResultRow(tab, row._currentIndex);
        }
      });
      columns.forEach(function (name) {
        const td = document.createElement('td');
        if (name === 'View_History_Match') {
          if (row.Matching_History_Index.length) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'view-row-button';
            button.textContent = '▶ View [' + row.Matching_History_Index.join(', ') + ']';
            button.addEventListener('click', function (event) {
              event.stopPropagation();
              selectResultRow(tab, row._currentIndex);
              openDetail(row._currentIndex);
            });
            td.appendChild(button);
          } else {
            td.textContent = '—';
          }
        } else if (name === 'Match_Status') {
          td.appendChild(statusPill(row.Match_Status));
        } else if (name === 'Similarity_Score') {
          td.className = 'score-cell';
          td.textContent = Number(row.Similarity_Score).toFixed(4);
        } else {
          const value = row[name] === undefined || row[name] === null ? '' : String(row[name]);
          td.textContent = value;
          td.title = value;
          if (name === 'Match_Reason') td.className = 'reason-cell';
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
  }

  function selectResultRow(tab, currentIndex) {
    state.selectedRows[tab] = currentIndex;
    const tableId = tab === 'exact' ? 'tableExact' : tab === 'potential' ? 'tablePotential' : 'tableNew';
    byId(tableId).querySelectorAll('tbody tr').forEach(function (row) {
      const selected = Number(row.dataset.currentIndex) === currentIndex;
      row.classList.toggle('selected', selected);
      row.setAttribute('aria-selected', String(selected));
    });
  }

  function renderResults() {
    renderSummary();
    renderTable('exact');
    renderTable('potential');
    renderTable('new');
    byId('resultsBadge').textContent = state.results.length
      ? state.results.length + ' records audited' : 'No audit yet';
    document.querySelectorAll('[data-export]').forEach(function (button) {
      const group = button.dataset.export;
      button.disabled = group === 'all' ? !state.results.length : !countStatus(STATUS[group]);
    });
  }

  function activateTab(tab) {
    if (!TABS.includes(tab)) return;
    state.activeTab = tab;
    TABS.forEach(function (name) {
      const active = name === tab;
      const button = byId('tab-' + name);
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', String(active));
      button.tabIndex = active ? 0 : -1;
      byId('panel-' + name).hidden = !active;
    });
  }

  function createRecordTable(data, historyIndex) {
    const table = document.createElement('table');
    table.className = 'record-table';
    const tbody = document.createElement('tbody');
    const entries = historyIndex === undefined
      ? Object.entries(data) : [['_history_index', historyIndex]].concat(Object.entries(data));
    entries.forEach(function (entry) {
      const tr = document.createElement('tr');
      const th = document.createElement('th');
      th.scope = 'row';
      th.textContent = entry[0] === '_history_index' ? 'History Index' : entry[0];
      const td = document.createElement('td');
      td.textContent = Array.isArray(entry[1]) ? JSON.stringify(entry[1]) : String(entry[1] === null ? '' : entry[1]);
      tr.append(th, td);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    return table;
  }

  function openDetail(currentIndex) {
    const result = state.results[currentIndex];
    if (!result) return notify('Could not resolve this row to a result.', true);
    const indices = Array.from(new Set(result.Matching_History_Index.concat(result.Top_K_Indices)))
      .filter(function (index) { return Number.isInteger(index) && index >= 0 && index < state.historyRows.length; });
    if (!indices.length) return notify('This new entry has no matching history record.', true);
    byId('detailSubtitle').textContent = 'Current row ' + (currentIndex + 1) + ' from ' + state.currentLabel
      + ' · history from ' + state.historyLabel;
    const meta = byId('detailMeta');
    meta.replaceChildren();
    const status = statusPill(result.Match_Status);
    const score = document.createElement('span');
    score.textContent = 'Score: ' + Number(result.Similarity_Score).toFixed(4);
    const divider = document.createElement('span');
    divider.className = 'meta-divider';
    const matches = document.createElement('span');
    matches.textContent = 'Matched history indices: [' + indices.join(', ') + ']';
    meta.append(status, divider, score, matches);
    byId('detailReason').textContent = 'Why flagged: ' + result.Match_Reason;
    const currentRecord = Object.assign({}, state.currentRows[currentIndex], {
      Match_Status: result.Match_Status,
      Similarity_Score: Number(result.Similarity_Score).toFixed(4),
      Match_Reason: result.Match_Reason
    });
    byId('currentRecord').replaceChildren(createRecordTable(currentRecord));
    function showHistory(index) {
      const tabs = byId('historyRecordTabs');
      tabs.replaceChildren();
      if (indices.length > 1) {
        indices.forEach(function (historyIndex, position) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = historyIndex === index ? 'active' : '';
          button.textContent = 'History #' + historyIndex + (position === 0 ? ' (best)' : '');
          button.addEventListener('click', function () { showHistory(historyIndex); });
          tabs.appendChild(button);
        });
      }
      byId('historyRecord').replaceChildren(createRecordTable(state.historyRows[index], index));
    }
    showHistory(indices[0]);
    byId('detailDialog').showModal();
  }

  function showInfo(title, content, asPreview) {
    byId('infoDialogTitle').textContent = title;
    const body = byId('infoDialogBody');
    body.replaceChildren();
    if (asPreview) {
      const pre = document.createElement('pre');
      pre.className = 'roles-preview';
      pre.textContent = content;
      body.appendChild(pre);
    } else {
      content.forEach(function (paragraph) {
        const p = document.createElement('p');
        p.textContent = paragraph;
        body.appendChild(p);
      });
    }
    byId('infoDialog').showModal();
  }

  function previewColumnRoles() {
    if (!state.historyRows.length) {
      showInfo('Column Classification Preview', 'Load history data first.', true);
      return;
    }
    const columns = state.keyColumns.length ? state.keyColumns : state.historyColumns;
    const roles = inferRoles(columns);
    const lines = [
      'Selected columns:',
      ...columns.map(function (name) { return '  • ' + name; }),
      '',
      'Detected roles:',
      '  Identifier                 → ' + (roles.invoice || '(none detected)'),
      '  Amount                     → ' + (roles.amount || '(none detected)'),
      '  Date                       → ' + (roles.date || '(none detected)'),
      '  Party / entity ID          → ' + (roles.vendorId || '(none detected)'),
      '  Party / entity name        → ' + (roles.vendorName || '(none detected)'),
      '  Match within same value    → ' + (roles.scope.length ? roles.scope.join(', ') : '(none detected)'),
      '',
      'Prototype role inference uses column names. The Python engine also profiles data values.'
    ];
    showInfo('Column Classification Preview', lines.join('\n'), true);
  }

  function showAbout() {
    showInfo('About Duplicate Audit Tool v2', [
      'This HTML page mirrors the desktop tool’s main workflow: load two datasets, select shared columns, run an audit, review the result tabs, inspect history matches, and export findings.',
      'This showcase runs locally in your browser. Its matching rules and cache are illustrative. The Python desktop app provides the full SQLite audit engine, Excel support, and persistent history cache.',
      'No cloud service or API key is used by this prototype.'
    ], false);
  }

  function openExportDialog() {
    if (!state.results.length) return notify('Run an audit before saving results.', true);
    byId('exportDialog').showModal();
  }

  function csvCell(value) {
    const text = Array.isArray(value) ? JSON.stringify(value) : String(value === undefined || value === null ? '' : value);
    return /[",\r\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
  }

  function downloadCsv(filename, columns, rows) {
    const lines = [columns.map(csvCell).join(',')].concat(rows.map(function (row) {
      return columns.map(function (name) { return csvCell(row[name]); }).join(',');
    }));
    const blob = new Blob(['\uFEFF' + lines.join('\r\n') + '\r\n'], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function exportResults(group) {
    const rows = group === 'all'
      ? state.results : state.results.filter(function (row) { return row.Match_Status === STATUS[group]; });
    if (!rows.length) return notify('There are no records in that report.', true);
    const columns = state.currentColumns.concat([
      'Match_Status', 'Similarity_Score', 'Match_Reason',
      'Matching_History_Index', 'Top_K_Indices', 'Top_K_Scores'
    ]);
    const names = { all: 'all', exact: 'Exact_match', potential: 'Potential_duplicate', new: 'New_entry' };
    downloadCsv('audit_results_' + names[group] + '.csv', columns, rows);
    setStatus('Downloaded ' + rows.length + ' ' + (group === 'all' ? 'audit results' : group + ' results') + ' as CSV.');
    notify('CSV report downloaded.');
  }

  function updateHistory() {
    if (!state.results.length || !state.historyRows.length) {
      notify('Run an audit before updating history.', true);
      return;
    }
    const fresh = state.results.filter(function (row) { return row.Match_Status === STATUS.new; });
    if (!fresh.length) return notify('No new entries to add to history.');
    if (!window.confirm('Add ' + fresh.length + ' new entries to a downloaded history CSV?')) return;
    const columns = Array.from(new Set(state.historyColumns.concat(state.currentColumns)));
    const rows = state.historyRows.concat(fresh.map(function (row) {
      const original = {};
      state.currentColumns.forEach(function (name) { original[name] = row[name]; });
      return original;
    }));
    downloadCsv('updated_history.csv', columns, rows);
    state.historyCache.clear();
    setStatus('Updated history downloaded with ' + fresh.length + ' new entries; prototype cache cleared.');
    notify('Updated history CSV downloaded.');
  }

  function resetHistoryCache() {
    if (!window.confirm('Clear the browser prototype’s history normalization cache?')) return;
    state.historyCache.clear();
    setStatus('Prototype history cache cleared. The next run will normalize history again.');
    notify('Prototype history cache cleared.');
  }

  function closeMenus() {
    ['settings', 'help'].forEach(function (name) {
      byId(name + 'Menu').hidden = true;
      byId(name + 'MenuButton').setAttribute('aria-expanded', 'false');
    });
  }

  function toggleMenu(name) {
    const wasOpen = !byId(name + 'Menu').hidden;
    closeMenus();
    if (!wasOpen) {
      byId(name + 'Menu').hidden = false;
      byId(name + 'MenuButton').setAttribute('aria-expanded', 'true');
    }
  }

  function initialize() {
    byId('loadDemoButton').addEventListener('click', function () {
      if (!state.demoMode && (state.historyRows.length || state.currentRows.length)
        && !window.confirm('Replace the loaded CSV data with demo data?')) return;
      loadDemoData();
      notify('Demo data reloaded.');
    });
    byId('browseHistoryButton').addEventListener('click', function () {
      byId('historyFileInput').value = '';
      byId('historyFileInput').click();
    });
    byId('browseCurrentButton').addEventListener('click', function () {
      byId('currentFileInput').value = '';
      byId('currentFileInput').click();
    });
    byId('historyFileInput').addEventListener('change', function (event) {
      state.pendingHistoryFile = event.target.files[0] || null;
      renderFileStates();
      if (state.pendingHistoryFile) setStatus('Selected history file: ' + state.pendingHistoryFile.name + '. Click Load.');
    });
    byId('currentFileInput').addEventListener('change', function (event) {
      state.pendingCurrentFile = event.target.files[0] || null;
      renderFileStates();
      if (state.pendingCurrentFile) setStatus('Selected current file: ' + state.pendingCurrentFile.name + '. Click Load.');
    });
    byId('loadHistoryButton').addEventListener('click', function () { loadCsvFile('history'); });
    byId('loadCurrentButton').addEventListener('click', function () { loadCsvFile('current'); });
    byId('selectAllButton').addEventListener('click', function () { chooseAllColumns(true); });
    byId('deselectAllButton').addEventListener('click', function () { chooseAllColumns(false); });
    byId('saveSelectionButton').addEventListener('click', saveColumnSelection);
    byId('previewRolesButton').addEventListener('click', previewColumnRoles);
    byId('runAuditButton').addEventListener('click', runAudit);
    byId('saveResultsButton').addEventListener('click', openExportDialog);
    byId('updateHistoryButton').addEventListener('click', updateHistory);
    byId('resetCacheButton').addEventListener('click', resetHistoryCache);
    byId('strictMode').addEventListener('change', function (event) {
      state.strict = event.target.checked;
      setStatus('Strict mode ' + (state.strict ? 'enabled' : 'disabled') + ' for the next audit.');
    });
    byId('settingsMenuButton').addEventListener('click', function (event) {
      event.stopPropagation();
      toggleMenu('settings');
    });
    byId('helpMenuButton').addEventListener('click', function (event) {
      event.stopPropagation();
      toggleMenu('help');
    });
    document.querySelectorAll('[data-action]').forEach(function (button) {
      button.addEventListener('click', function () {
        const action = button.dataset.action;
        closeMenus();
        if (action === 'preview-roles') previewColumnRoles();
        if (action === 'reset-cache') resetHistoryCache();
        if (action === 'about') showAbout();
      });
    });
    document.addEventListener('click', function (event) {
      if (!event.target.closest('.menu-wrap')) closeMenus();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeMenus();
    });
    document.querySelectorAll('.result-tab').forEach(function (button) {
      button.addEventListener('click', function () { activateTab(button.dataset.tab); });
      button.addEventListener('keydown', function (event) {
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        const step = event.key === 'ArrowRight' ? 1 : -1;
        const next = TABS[(TABS.indexOf(button.dataset.tab) + step + TABS.length) % TABS.length];
        activateTab(next);
        byId('tab-' + next).focus();
      });
    });
    document.querySelectorAll('.view-selection').forEach(function (button) {
      button.addEventListener('click', function () {
        const index = state.selectedRows[button.dataset.view];
        if (index === null) return notify('Select a result row first.', true);
        openDetail(index);
      });
    });
    document.querySelectorAll('[data-close-dialog]').forEach(function (button) {
      button.addEventListener('click', function () { button.closest('dialog').close(); });
    });
    document.querySelectorAll('[data-export]').forEach(function (button) {
      button.addEventListener('click', function () { exportResults(button.dataset.export); });
    });
    loadDemoData();
  }

  initialize();
})();
