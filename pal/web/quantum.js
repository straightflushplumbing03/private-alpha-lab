/* PAL Quantum dashboard. Renders only API payloads. */

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function num(x, d = 4) {
  if (x === null || x === undefined || Number.isNaN(Number(x))) return "–";
  if (!Number.isFinite(Number(x))) return "∞";
  return Number(x).toFixed(d);
}

async function api(path) {
  const res = await fetch(path, {headers: {"Content-Type": "application/json"}});
  if (res.status === 401) { window.location.href = "/login"; throw new Error("unauth"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function renderTop(payload) {
  const rows = payload.top || [];
  $("top-note").textContent = payload.note || "";
  const search = payload.search;
  $("top-meta").textContent = search
    ? `${search.symbol || ""} ${search.interval || ""} · tested ${search.n_tested} · skipped ${search.n_skipped} · passed screen ${search.n_selected} · source ${payload.source}`
    : `source ${payload.source || "none"}`;
  if (!rows.length) {
    $("top-table").innerHTML = "<p class='muted'>No discovery trials are stored yet.</p>";
    $("reasons").innerHTML = "";
    return;
  }
  const head = ["#", "Condition", "Side", "Horizon", "OOS trades", "Expectancy", "Profit factor", "Win rate", "Max DD", "DSR", "FDR q", "Screen"];
  const body = rows.map((r) => `<tr>
    <td>${esc(r.rank)}</td>
    <td>${esc(r.expression)}</td>
    <td>${esc(r.side)}</td>
    <td>${esc(r.horizon)}</td>
    <td class="num">${esc(r.oos_trades)}</td>
    <td class="num">${num(r.oos_expectancy)}</td>
    <td class="num">${num(r.oos_profit_factor, 3)}</td>
    <td class="num">${num(r.oos_win_rate, 3)}</td>
    <td class="num">${num(r.oos_max_drawdown, 2)}</td>
    <td class="num">${num(r.dsr, 3)}</td>
    <td class="num">${num(r.q_value, 3)}</td>
    <td>${r.passed ? "passed" : "failed"}</td>
  </tr>`).join("");
  $("top-table").innerHTML = `<table><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`;
  $("reasons").innerHTML = rows.map((r) =>
    `<h3>${esc(r.rank)}. ${esc(r.expression)} · ${esc(r.side)} · ${esc(r.horizon)}</h3><p>${esc(r.reason)}</p>`
  ).join("");
}

function renderLife(rows) {
  if (!rows.length) {
    $("lifecycle").innerHTML = "<p class='muted'>No candidate has passed the screen into forward paper.</p>";
    return;
  }
  const body = rows.map((r) => `<tr>
    <td>${esc(r.strategy_key)}</td>
    <td>${esc(r.state)}</td>
    <td class="num">${esc(r.trading_days_elapsed)}</td>
    <td class="num">${esc(r.window_min_days)}</td>
    <td class="num">${esc(r.window_target_days)}</td>
    <td class="num">${num(r.forward_expectancy)}</td>
    <td class="num">${num(r.backtest_expectancy)}</td>
  </tr>`).join("");
  $("lifecycle").innerHTML = `<table><thead><tr>
    <th>Trial</th><th>State</th><th>Sessions</th><th>Mark</th><th>Window</th>
    <th>Forward expectancy</th><th>Backtest expectancy</th>
  </tr></thead><tbody>${body}</tbody></table>`;
}

async function main() {
  try {
    const snap = await api("/api/quantum");
    $("status-conn").textContent = "connected";
    $("limits").textContent = snap.source_limits || "";
    renderTop(snap.top || {});
    renderLife(snap.lifecycle || []);
  } catch (err) {
    $("status-conn").textContent = "error";
    $("top-note").textContent = err.message;
  }
}

const logout = $("logout");
if (logout) logout.addEventListener("click", async () => {
  await fetch("/api/logout", {method: "POST"});
  window.location.href = "/login";
});
main();
