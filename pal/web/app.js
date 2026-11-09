/* Private Alpha Lab — dashboard client.
   Renders only data returned by the API; every figure traces to a stored record. */

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}
function num(x, d = 2) {
  if (x === null || x === undefined || Number.isNaN(x)) return '–';
  if (x === Infinity) return '∞';
  return Number(x).toFixed(d);
}
function pct(x, d = 2) {
  if (x === null || x === undefined || Number.isNaN(x)) return '–';
  return (Number(x) * 100).toFixed(d) + '%';
}
function money(x) {
  if (x === null || x === undefined || Number.isNaN(x)) return '–';
  return Number(x).toLocaleString(undefined, {maximumFractionDigits: 2});
}

async function api(path, opts) {
  const res = await fetch(path, Object.assign({headers: {'Content-Type': 'application/json'}}, opts));
  if (res.status === 401) { window.location.href = '/login'; throw new Error('unauth'); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

function flagClass(f) {
  if (f === 'no_major_flags') return 'good';
  if (f === 'fails_out_of_sample' || f === 'unprofitable_after_costs') return 'bad';
  return 'warn';
}
function flags(list) {
  return (list || []).map(f => `<span class="tag-flag ${flagClass(f)}">${esc(f)}</span>`).join('');
}

const EVIDENCE_LABEL = {
  paper_confirmed: 'paper-confirmed',
  robust_out_of_sample: 'robust OOS',
  out_of_sample: 'out-of-sample',
  failed_out_of_sample: 'failed OOS',
  in_sample_only: 'in-sample only',
  none: 'no trades',
};
function evidenceClass(e) {
  if (e === 'paper_confirmed' || e === 'robust_out_of_sample') return 'good';
  if (e === 'failed_out_of_sample') return 'bad';
  return 'warn';
}
function evidenceTag(e) {
  if (!e) return '<span class="muted">–</span>';
  return `<span class="tag-flag ${evidenceClass(e)}">${esc(EVIDENCE_LABEL[e] || e)}</span>`;
}
function robustClass(v) {
  if (v === 'robust') return 'good';
  if (v === 'fragile' || v === 'disqualified') return 'bad';
  return 'warn';
}
function robustTag(v) {
  if (!v) return '<span class="muted">–</span>';
  return `<span class="tag-flag ${robustClass(v)}">${esc(v)}</span>`;
}

function table(headers, rows, opts = {}) {
  const th = headers.map(h => `<th class="${h.num ? 'num' : ''}">${esc(h.label)}</th>`).join('');
  const tr = rows.length
    ? rows.map(r => '<tr>' + headers.map(h => {
        const v = h.render ? h.render(r) : esc(r[h.key]);
        return `<td class="${h.num ? 'num' : ''}">${v}</td>`;
      }).join('') + '</tr>').join('')
    : `<tr><td colspan="${headers.length}" class="muted">${esc(opts.empty || 'No records yet.')}</td></tr>`;
  return `<table><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table>`;
}

function log(msg) {
  const el = $('action-log');
  el.textContent = (typeof msg === 'string' ? msg : JSON.stringify(msg, null, 2));
}

/* ---- renderers ---- */
function renderKpis(d) {
  const disc = d.discovery, best = d.best_strategies, paper = d.paper_trading;
  $('kpi-experiments').textContent = disc.total_experiments;
  $('kpi-experiments-sub').textContent =
    `${disc.completed} completed · ${disc.no_trade_experiments} no-trade retained`;
  $('kpi-validated').textContent = best.validated_count;
  $('kpi-datasets').textContent = d.market_overview.datasets.length;
  $('kpi-datasets-sub').textContent = 'stored datasets';
  const ret = paper.summary.total_return_pct;
  const el = $('kpi-paper');
  el.textContent = (ret >= 0 ? '+' : '') + num(ret, 2) + '%';
  el.className = 'kpi ' + (ret > 0 ? 'pos' : ret < 0 ? 'neg' : 'neutral');
  $('kpi-paper-sub').textContent = `${paper.summary.runs} simulated runs`;
}

function renderUniverses(mo) {
  const u = mo.universes;
  let html = '';
  for (const [key, v] of Object.entries(u)) {
    html += `<h3 style="margin-top:0">${esc(v.label)}</h3>`;
    if (v.criteria) {
      html += '<div class="small muted">' + Object.entries(v.criteria)
        .map(([k, val]) => `${esc(k.replace(/_/g, ' '))}: ${esc(val)}`).join(' · ') + '</div>';
    }
    if (v.symbols) html += `<div class="mono small">${esc(v.symbols.join('  '))}</div>`;
    if (v.note) html += `<div class="small muted">${esc(v.note)}</div>`;
  }
  $('universes').innerHTML = html;
}

function renderDatasets(mo) {
  $('datasets-table').innerHTML = table([
    {label: 'Symbol', key: 'symbol'},
    {label: 'Class', key: 'asset_class'},
    {label: 'Interval', key: 'interval'},
    {label: 'Source', key: 'source'},
    {label: 'Provenance', render: r => {
      const synthetic = String(r.source || '').toLowerCase().includes('synthetic');
      return `<span class="tag-flag ${synthetic ? 'warn' : 'good'}">` +
             `${synthetic ? 'synthetic' : 'real feed'}</span>`;
    }},
    {label: 'Rows', key: 'row_count', num: true},
    {label: 'Completeness', num: true,
      render: r => pct(r.completeness, 1)},
    {label: 'License', render: r => `<span class="small muted">${esc(r.license)}</span>`},
  ], mo.datasets, {empty: 'No datasets stored yet. Fetch data to begin.'});
}

function renderDataStatus(ds) {
  $('connections').innerHTML = table([
    {label: 'Source', key: 'source'},
    {label: 'Available', render: r =>
      `<span class="pill ${r.available ? 'ok' : 'bad'}">${r.available ? 'yes' : 'no'}</span>`},
    {label: 'Credentials', render: r => r.requires_credentials ? 'required' : 'none'},
    {label: 'Note', render: r => `<span class="small muted">${esc(r.note)}</span>`},
  ], ds.connections);
  const cov = Object.entries(ds.coverage);
  $('coverage').innerHTML = cov.length ? table([
    {label: 'Asset class', key: 'k'},
    {label: 'Datasets', key: 'datasets', num: true},
    {label: 'Rows', key: 'rows', num: true},
    {label: 'Avg completeness', num: true, render: r => pct(r.avg_completeness, 1)},
  ], cov.map(([k, v]) => Object.assign({k}, v))) : '<span class="muted">No coverage recorded.</span>';
}

function renderDiscovery(disc) {
  const rows = Object.entries(disc.by_strategy || {}).map(([k, v]) => ({k, v}));
  const ev = Object.entries(disc.evidence_levels || {})
    .map(([k, v]) => `<span class="tag-flag ${evidenceClass(k)}">${esc(EVIDENCE_LABEL[k] || k)}: ${v}</span>`)
    .join(' ') || '<span class="muted">no experiments</span>';
  const rob = Object.entries(disc.robustness_verdicts || {})
    .map(([k, v]) => `<span class="tag-flag ${robustClass(k)}">${esc(k)}: ${v}</span>`)
    .join(' ') || '<span class="muted">not assessed</span>';
  $('discovery').innerHTML = `
    <div class="grid cols-3" style="margin-bottom:10px">
      <div><div class="kpi sm">${disc.total_experiments}</div><div class="kpi-label">experiments</div></div>
      <div><div class="kpi sm pos">${disc.positive_out_of_sample}</div><div class="kpi-label">positive OOS</div></div>
      <div><div class="kpi sm">${disc.no_trade_experiments}</div><div class="kpi-label">no-trade (retained)</div></div>
    </div>
    <div class="small muted">Evidence levels</div>
    <div style="margin:4px 0 8px">${ev}</div>
    <div class="small muted">Robustness verdicts (adversarial battery)</div>
    <div style="margin:4px 0 8px">${rob}</div>
    <div class="notice">${esc(disc.note)}</div>` +
    table([{label: 'Strategy', key: 'k'}, {label: 'Experiments', key: 'v', num: true}],
          rows, {empty: 'No experiments recorded yet.'});
}

function renderRisk(risk) {
  $('risk').innerHTML = `
    <div class="grid cols-3" style="margin-bottom:10px">
      <div><div class="kpi sm neg">${pct(risk.worst_max_drawdown_pct, 2)}</div>
        <div class="kpi-label">worst max drawdown</div></div>
      <div><div class="kpi sm">${pct(risk.average_max_drawdown_pct, 2)}</div>
        <div class="kpi-label">average max drawdown</div></div>
      <div><div class="kpi sm">${risk.strategies_with_trades}</div>
        <div class="kpi-label">strategies with trades</div></div>
    </div>
    <div class="notice">${esc(risk.note)}</div>` +
    table([
      {label: 'Strategy', key: 'strategy_key'},
      {label: 'Max DD', num: true, render: r => pct(r.max_drawdown_pct, 2)},
      {label: 'Profit factor', num: true, render: r => num(r.profit_factor, 2)},
      {label: 'Expectancy', num: true, render: r => num(r.expectancy, 4)},
    ], risk.top_drawdowns, {empty: 'No strategies with trades yet.'});
}

function renderExperiments(exps) {
  $('experiments').innerHTML = table([
    {label: 'Run', render: r => `<span class="mono small">${esc(r.run_id)}</span>`},
    {label: 'Strategy', key: 'strategy_key'},
    {label: 'Status', render: r => {
      const c = r.status === 'completed' ? '' : 'warn';
      return `<span class="tag-flag ${c}">${esc(r.status)}</span>`;
    }},
    {label: 'Evidence', render: r => evidenceTag(r.evidence)},
    {label: 'Robustness', render: r => robustTag(r.robustness)},
    {label: 'Trades', key: 'trades', num: true},
    {label: 'OOS trades', key: 'oos_trades', num: true},
    {label: 'Expectancy', num: true, render: r => num(r.expectancy, 4)},
    {label: 'OOS expectancy', num: true, render: r => {
      const cls = r.oos_expectancy > 0 ? 'pos' : r.oos_expectancy < 0 ? 'neg' : '';
      return `<span class="${cls}">${num(r.oos_expectancy, 4)}</span>`;
    }},
  ], exps, {empty: 'No experiments yet. Run a campaign.'});
}

function renderRanking(ranked) {
  $('ranking').innerHTML = table([
    {label: 'Score', key: 'score', num: true},
    {label: 'Strategy', key: 'strategy_key'},
    {label: 'Evidence', render: r => evidenceTag(r.evidence)},
    {label: 'Robustness', render: r => robustTag(r.robustness_verdict)},
    {label: 'Flags', render: r => flags(r.flags)},
  ], ranked, {empty: 'No experiments to rank yet.'});
}

function renderValidated(val) {
  if (!val.length) {
    $('validated').innerHTML = '<div class="notice">No strategy has met the ' +
      'out-of-sample validation bar yet. This is the expected, honest state ' +
      'until a strategy survives a full validation split with adequate sample size.</div>';
    return;
  }
  $('validated').innerHTML = table([
    {label: 'Score', key: 'score', num: true},
    {label: 'Strategy', key: 'strategy_key'},
    {label: 'Expectancy', num: true, render: r => num((r.metrics || {}).expectancy, 4)},
    {label: 'OOS expectancy', num: true, render: r => num((r.oos || {}).expectancy, 4)},
  ], val);
}

function renderPaper(paper) {
  const s = paper.summary;
  const fwd = paper.forward_observations || {};
  const fwdRuns = (fwd.observations || []).slice(0, 10);
  $('paper').innerHTML = `
    <div class="grid cols-4" style="margin-bottom:10px">
      <div><div class="kpi sm">${s.runs}</div><div class="kpi-label">simulated runs</div></div>
      <div><div class="kpi sm">${money(s.total_starting_equity)}</div><div class="kpi-label">starting equity</div></div>
      <div><div class="kpi sm">${money(s.total_current_equity)}</div><div class="kpi-label">current equity</div></div>
      <div><div class="kpi sm ${s.total_return_pct > 0 ? 'pos' : s.total_return_pct < 0 ? 'neg' : ''}">
        ${num(s.total_return_pct, 2)}%</div><div class="kpi-label">simulated return</div></div>
    </div>
    <div class="notice">${esc(paper.mode_note)}</div>` +
    table([
      {label: 'Run', render: r => `<span class="mono small">${esc(r.run_id)}</span>`},
      {label: 'Strategy', key: 'strategy_key'},
      {label: 'Start equity', num: true, render: r => money(r.starting_equity)},
      {label: 'Last equity', num: true, render: r => money(r.last_equity)},
      {label: 'Started', key: 'started_at'},
    ], paper.recent_runs, {empty: 'No paper runs yet.'}) +
    `<h3>Forward paper observations</h3>` +
    table([
      {label: 'Strategy', key: 'strategy_key'},
      {label: 'Symbol', key: 'symbol'},
      {label: 'Signals', key: 'signals', num: true},
      {label: 'MAE', num: true, render: r => num(r.mean_mae_pct, 4)},
      {label: 'MFE', num: true, render: r => num(r.mean_mfe_pct, 4)},
      {label: 'Missed fills', key: 'missed_fills', num: true},
    ], fwdRuns, {empty: 'No forward observations recorded yet.'});
}

function fillDatasetSelects(mo) {
  const opts = mo.datasets.map(d =>
    `<option value="${d.id}">#${d.id} ${esc(d.symbol)} ${esc(d.interval)} ${esc(d.source)} (${d.row_count} rows)</option>`
  ).join('') || '<option value="">no datasets</option>';
  ['c-dataset', 'p-dataset', 'pt-dataset'].forEach(id => { $(id).innerHTML = opts; });
}

async function loadAll() {
  const d = await api('/api/dashboard');
  $('status-conn').textContent = 'connected';
  $('status-conn').className = 'pill ok';
  renderKpis(d);
  renderUniverses(d.market_overview);
  renderDatasets(d.market_overview);
  renderDataStatus(d.data_status);
  renderDiscovery(d.discovery);
  renderRisk(d.risk);
  renderExperiments(d.active_experiments);
  renderPaper(d.paper_trading);
  fillDatasetSelects(d.market_overview);
  try {
    const r = await api('/api/ranking');
    renderRanking(r.ranked);
    renderValidated(r.validated);
  } catch (e) { /* ranking optional */ }
}

async function loadStrategies() {
  const s = await api('/api/strategies');
  $('pt-strategy').innerHTML = s.strategies.map(x =>
    `<option value="${esc(x.key)}">${esc(x.key)}</option>`).join('');
}

function wireForms() {
  $('form-fetch').addEventListener('submit', async (e) => {
    e.preventDefault(); log('Fetching data…');
    try {
      const out = await api('/api/datasets/fetch', {method: 'POST', body: JSON.stringify({
        adapter: $('f-adapter').value, symbol: $('f-symbol').value,
        interval: $('f-interval').value, start: $('f-start').value, end: $('f-end').value,
      })});
      log(out); await loadAll();
    } catch (err) { log('Error: ' + err.message); }
  });
  $('form-campaign').addEventListener('submit', async (e) => {
    e.preventDefault(); log('Running campaign… (this can take a moment)');
    try {
      const out = await api('/api/campaigns/run', {method: 'POST', body: JSON.stringify({
        dataset_id: $('c-dataset').value,
        include_generated: $('c-generated').value === 'true',
        quantile: parseFloat($('c-quantile').value),
      })});
      log(`Campaign complete: ${out.n_candidates} candidates evaluated.`);
      await loadAll();
    } catch (err) { log('Error: ' + err.message); }
  });
  $('form-patterns').addEventListener('submit', async (e) => {
    e.preventDefault(); log('Searching patterns…');
    try {
      const out = await api('/api/patterns/discover', {method: 'POST', body: JSON.stringify({
        dataset_id: $('p-dataset').value,
        horizon: parseInt($('p-horizon').value, 10),
        quantile: parseFloat($('p-quantile').value),
      })});
      log(out);
    } catch (err) { log('Error: ' + err.message); }
  });
  $('form-paper').addEventListener('submit', async (e) => {
    e.preventDefault(); log('Running paper simulation…');
    try {
      const out = await api('/api/paper/run', {method: 'POST', body: JSON.stringify({
        dataset_id: $('pt-dataset').value, strategy_key: $('pt-strategy').value,
      })});
      log(`Paper run ${out.run_id}: ${out.closed_trades} closed trades, ` +
          `realized P&L ${money(out.realized_pnl)}.`);
      await loadAll();
    } catch (err) { log('Error: ' + err.message); }
  });
  $('logout').addEventListener('click', async () => {
    await fetch('/api/logout', {method: 'POST'});
    window.location.href = '/login';
  });
}

(async function init() {
  try {
    const s = await api('/api/session');
    $('whoami').textContent = s.email + ' · ' + s.role;
  } catch (e) { return; }
  wireForms();
  try { await loadStrategies(); } catch (e) {}
  try { await loadAll(); }
  catch (e) { $('status-conn').textContent = 'error'; $('status-conn').className = 'pill bad'; }
})();
