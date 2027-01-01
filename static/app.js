(function () {
  'use strict';

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  const state = {
    buyByDate: {},
    sellByDate: {},
    dates: [],          // all dates that have any signal (desc)
    allDatesSet: new Set(),
    selectedDate: null,
    mode: 'buy',        // 'buy' | 'sell'
    search: '',
  };

  function fmtDate(iso) {
    if (!iso) return '—';
    const d = new Date(iso + 'T00:00:00Z');
    if (Number.isNaN(d.getTime())) return iso;
    const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
    return `${d.getUTCDate()} ${months[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
  }

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function setStatus(text, ok = true) {
    const label = $('#live-label');
    const dot = $('#status-dot');
    if (label) label.textContent = text;
    if (dot) {
      dot.style.background = ok ? '#35b37a' : '#d46a5a';
      dot.style.boxShadow = ok ? '0 0 0 4px rgba(53,179,122,.12)' : '0 0 0 4px rgba(212,106,90,.12)';
    }
  }

  async function loadData() {
    setStatus('Loading...');
    let data = null;
    // Prefer local API when running server.py
    try {
      const res = await fetch('/api/scan_buy_sell', { headers: { 'Accept': 'application/json' }, cache: 'no-store' });
      if (res.ok) {
        data = await res.json();
        if (!data.ok) data = null;
      }
    } catch (_) { /* static mode */ }

    // Fallback to prebuilt static data (GitHub Pages)
    if (!data && window.__SCAN_DATA__) {
      data = { ok: true, buy: window.__SCAN_DATA__.buy || {}, sell: window.__SCAN_DATA__.sell || {} };
    }

    if (!data) throw new Error('No scan data available');

    state.buyByDate = (data.buy && typeof data.buy === 'object' && !Array.isArray(data.buy)) ? data.buy : {};
    state.sellByDate = (data.sell && typeof data.sell === 'object' && !Array.isArray(data.sell)) ? data.sell : {};

    const set = new Set([...Object.keys(state.buyByDate), ...Object.keys(state.sellByDate)]);
    state.allDatesSet = set;
    state.dates = [...set].sort((a, b) => b.localeCompare(a)); // newest first

    // default selected date: newest date with any signal
    state.selectedDate = state.dates[0] || null;
    setStatus('Ready');
  }

  function getBuy(date) { return (state.buyByDate[date] || []); }
  function getSell(date) { return (state.sellByDate[date] || []); }

  function renderDateList() {
    const list = $('#date-list');
    if (!list) return;
    const q = (state.search || '').trim().toLowerCase();
    const dates = state.dates.filter(d => !q || d.includes(q) || fmtDate(d).toLowerCase().includes(q));

    if (!dates.length) {
      list.innerHTML = '<div class="scan-note" style="padding:12px">No dates found.</div>';
      return;
    }

    list.innerHTML = dates.map(d => {
      const b = getBuy(d).length;
      const s = getSell(d).length;
      const active = d === state.selectedDate ? 'active' : '';
      return `
        <div class="scan-date-item ${active}" data-date="${esc(d)}" role="button" tabindex="0">
          <div>
            <div class="d">${esc(fmtDate(d))}</div>
            <div class="muted" style="font-size:12px">${esc(d)}</div>
          </div>
          <div class="c"><span style="color:#0b7a5c">B ${b}</span> &nbsp; <span style="color:#c04b3a">S ${s}</span></div>
        </div>`;
    }).join('');

    list.querySelectorAll('[data-date]').forEach(el => {
      const pick = () => {
        state.selectedDate = el.getAttribute('data-date');
        renderAll();
        // keep selected visible
        el.scrollIntoView({ block: 'nearest' });
      };
      el.addEventListener('click', pick);
      el.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
    });
  }

  function renderSummary() {
    const d = state.selectedDate;
    $('#selected-date-label').textContent = d ? fmtDate(d) : '—';
    $('#selected-date-sub').textContent = d ? `1H 3-candle signals · ${d}` : 'No date selected';
    const buy = d ? getBuy(d) : [];
    const sell = d ? getSell(d) : [];
    $('#buy-count').textContent = String(buy.length);
    $('#sell-count').textContent = String(sell.length);
    $('#buy-note').textContent = buy.length === 1 ? 'stock' : 'stocks';
    $('#sell-note').textContent = sell.length === 1 ? 'stock' : 'stocks';
  }

  function renderTable() {
    const d = state.selectedDate;
    const mode = state.mode;
    const rows = d ? (mode === 'buy' ? getBuy(d) : getSell(d)) : [];
    $('#table-kicker').textContent = mode === 'buy' ? 'BUY signals (Gap-up: C1 green O=L, C1 O > C3 H, C2 red, C3 close < C2 low)' : 'SELL signals (Gap-down: C1 red O=H, C1 O < C3 L, C2 green, C3 close > C2 high)';
    $('#table-title').textContent = d ? fmtDate(d) : '—';
    $('#table-count').textContent = `${rows.length} ${rows.length === 1 ? 'stock' : 'stocks'}`;
    $('#results-heading').textContent = d ? `1H 3-candle signals for ${fmtDate(d)}` : '1H 3-candle signals';
    $('#results-sub').textContent = d
      ? `Showing ${mode.toUpperCase()} matches for ${d} (last 10 trading sessions, 1H candles, F&O cash OHLC).`
      : 'Select a date to see matching BUY and SELL stocks.';

    const body = $('#results-body');
    if (!body) return;
    if (!d) {
      body.innerHTML = '<tr><td colspan="15" class="muted" style="padding:18px">Select a date.</td></tr>';
      return;
    }
    if (!rows.length) {
      body.innerHTML = `<tr><td colspan="15" class="muted" style="padding:18px">No ${mode.toUpperCase()} signals for ${esc(fmtDate(d))}.</td></tr>`;
      return;
    }

    body.innerHTML = rows.map(r => {
      const conds = mode === 'buy'
        ? ['C1 green','C1 O=L','C1 O>C3 H','C2 red','C3 C<C2 L']
        : ['C1 red','C1 O=H','C1 O<C3 L','C2 green','C3 C>C2 H'];
      const signal = mode === 'buy'
        ? '<span class="pill-buy">BUY</span>'
        : '<span class="pill-sell">SELL</span>';
      const time = (r.candle_ts || '').replace('T', ' ').replace('+05:30', ' IST');
      return `
        <tr>
          <td><strong>${esc(r.symbol)}</strong><div class="muted" style="font-size:12px">${esc(r.company_name || '')}</div></td>
          <td class="num">${esc(time || '')}</td>
          <td class="num">${Number(r.open).toFixed(2)}</td>
          <td class="num">${Number(r.high).toFixed(2)}</td>
          <td class="num">${Number(r.low).toFixed(2)}</td>
          <td class="num">${Number(r.close).toFixed(2)}</td>
          <td class="num">${Number(r.prev_open).toFixed(2)}</td>
          <td class="num">${Number(r.prev_high).toFixed(2)}</td>
          <td class="num">${Number(r.prev_low).toFixed(2)}</td>
          <td class="num">${Number(r.prev_close).toFixed(2)}</td>
          <td class="num">${Number(r.p2_open ?? 0).toFixed(2)}</td>
          <td class="num">${Number(r.p2_high ?? 0).toFixed(2)}</td>
          <td class="num">${Number(r.p2_low ?? 0).toFixed(2)}</td>
          <td class="num">${Number(r.p2_close ?? 0).toFixed(2)}</td>
          <td>${signal}<div class="muted" style="font-size:11px;margin-top:4px">${esc(conds.join(' · '))}</div></td>
        </tr>`;
    }).join('');
  }

  function renderTabs() {
    $$('#tab-buy, #tab-sell').forEach(btn => {
      const m = btn.getAttribute('data-mode');
      btn.classList.toggle('active', m === state.mode);
    });
  }

  function renderAll() {
    renderTabs();
    renderSummary();
    renderDateList();
    renderTable();
  }

  function bind() {
    $('#tab-buy').addEventListener('click', () => { state.mode = 'buy'; renderAll(); });
    $('#tab-sell').addEventListener('click', () => { state.mode = 'sell'; renderAll(); });

    $('#date-search').addEventListener('input', (e) => {
      state.search = e.target.value || '';
      renderDateList();
    });
  }

  async function boot() {
    bind();
    try {
      await loadData();
      renderAll();
    } catch (err) {
      console.error(err);
      setStatus('Error loading data', false);
      const body = $('#results-body');
      if (body) body.innerHTML = `<tr><td colspan="15" style="padding:18px;color:#c04b3a">Failed to load data: ${esc(err.message)}</td></tr>`;
      const list = $('#date-list');
      if (list) list.innerHTML = `<div style="padding:12px;color:#c04b3a">Failed to load dates.</div>`;
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
