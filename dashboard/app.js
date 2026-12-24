/* smoothsales KPI dashboard (static single-page app, no build step).
 * Data: one JSON payload (schema_version 1) from ./api/data (n8n workflow 07, behind the session)
 * or ./data.json (static mode). ?data=<url> overrides. See dashboard/README.md.
 * Session UI calls /auth/me, /auth/logout, /auth/members, and /auth/invite on the same host.
 * Those paths are host-root (not under /<client_id>/), so this file works at
 * https://<custom-domain>/ and at https://<n8n-host>/<client_id>/. Data stays ./api/data. */
(function () {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const $ = (id) => document.getElementById(id);
  const DAY = 86400000;

  const state = {
    payload: null, period: null, selection: null, sort: { key: null, dir: 'desc' }, query: '',
    lastFocus: null, session: null,
    drawerTab: 'deals', messageId: null, messageMode: 'template',
    view: 'flow', ops: null, dealId: null, editing: false, funnel: [],
  };

  const Msg = globalThis.ssMessages;
  if (!Msg) throw new Error('dashboard/messages.js must load before app.js');
  const Ops = globalThis.ssOps;
  if (!Ops) throw new Error('dashboard/ops.js must load before app.js');

  // ---------------------------------------------------------------- utils
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const svgEl = (tag, attrs = {}, parent) => {
    const e = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) e.setAttribute(k, v);
    if (parent) parent.appendChild(e);
    return e;
  };
  const parseT = (s) => (s ? Date.parse(s) : NaN);
  const daysBetween = (a, b) => (b - a) / DAY;
  const uniq = (arr) => Array.from(new Set(arr));

  function tzParts(date, tz) {
    const f = new Intl.DateTimeFormat('en-US', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' });
    const p = Object.fromEntries(f.formatToParts(date).map((x) => [x.type, x.value]));
    return { y: +p.year, m: +p.month, d: +p.day, hh: +p.hour, mm: +p.minute, ss: +p.second };
  }
  // instant of local midnight on Jan 1 of the current year in tz
  function yearStart(now, tz) {
    const { y } = tzParts(now, tz);
    let guess = Date.UTC(y, 0, 1, 0, 0, 0);
    for (let i = 0; i < 3; i++) {
      const p = tzParts(new Date(guess), tz);
      const asUTC = Date.UTC(p.y, p.m - 1, p.d, p.hh, p.mm, p.ss);
      const diff = asUTC - Date.UTC(y, 0, 1);
      if (!diff) break;
      guess -= diff;
    }
    return guess;
  }
  function periodStart(id, now, tz) {
    const m = /^(\d+)d$/.exec(id);
    if (m) return now - (+m[1]) * DAY;
    if (id === 'ytd') return yearStart(now, tz);
    if (id === 'all') return -Infinity;
    return now - 90 * DAY;
  }

  function money(v, cur, compact) {
    if (v === null || v === undefined || isNaN(v)) return '—';
    try {
      return new Intl.NumberFormat(undefined, { style: 'currency', currency: cur || 'USD', maximumFractionDigits: compact && Math.abs(v) >= 1e6 ? 1 : 0, notation: compact ? 'compact' : 'standard' }).format(v);
    } catch (e) { return Math.round(v).toLocaleString(); }
  }
  function pct(x) { return x === null || x === undefined || isNaN(x) ? '—' : Math.round(x * 100) + '%'; }
  function num(x, d = 0) { return x === null || x === undefined || isNaN(x) ? '—' : Number(x).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }); }
  function fmtDate(s, tz) {
    const t = parseT(s); if (isNaN(t)) return '—';
    return new Intl.DateTimeFormat(undefined, { timeZone: tz, day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(t));
  }
  function fmtDateTime(s, tz) {
    const t = parseT(s); if (isNaN(t)) return '—';
    return new Intl.DateTimeFormat(undefined, { timeZone: tz, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(t));
  }

  // ---------------------------------------------------------------- data loading
  function clientFromPath() {
    const parts = location.pathname.split('/').filter(Boolean);
    const last = parts[parts.length - 1];
    if (last && /\.[a-z]+$/i.test(last)) parts.pop();
    return parts[parts.length - 1] || null;
  }
  // Host-root. Do not prefix with the client slug: /auth/* is served on the n8n host and on a custom domain.
  function authPath(suffix) {
    return '/auth/' + String(suffix || '').replace(/^\/+/, '');
  }
  async function fetchJSON(url) {
    const r = await fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
    if (r.status === 401) {
      const err = new Error('Sign-in required');
      err.code = 'unauthorized';
      location.replace(authPath('login') + '?next=' + encodeURIComponent(location.pathname + location.search));
      throw err;
    }
    if (!r.ok) throw new Error(url + ' → HTTP ' + r.status);
    const ct = r.headers.get('content-type') || '';
    if (!ct.includes('json')) throw new Error(url + ' → not JSON');
    return r.json();
  }
  async function loadPayload() {
    const q = new URLSearchParams(location.search);
    if (q.get('data')) return fetchJSON(q.get('data'));
    const mode = q.get('source') || 'auto';
    const errors = [];
    if (mode !== 'static') {
      try { return await fetchJSON('./api/data'); } catch (e) {
        if (e.code === 'unauthorized') throw e;
        errors.push(e.message); if (mode === 'api') throw e;
      }
    }
    try { return await fetchJSON('./data.json'); } catch (e) { errors.push(e.message); }
    throw new Error('Could not load dashboard data. ' + errors.join(' · '));
  }

  // ---------------------------------------------------------------- model
  function cfg() { return state.payload.dashboard || {}; }
  function tz() { return (state.payload.client && state.payload.client.timezone) || 'UTC'; }
  function nowMs() { const t = parseT(state.payload.generated_at); return isNaN(t) ? Date.now() : t; }
  function stageCfg(title) { return ((state.payload.stages_config || cfg().stages) || []).find((s) => s.title === title) || null; }

  function dealDays(d) {
    const t = parseT(d.stage_entered_at); if (isNaN(t)) return null;
    return Math.max(0, daysBetween(t, nowMs()));
  }
  function isStuck(d) {
    const sc = stageCfg(d.stage); if (!sc || sc.stuck_after_days === null || sc.stuck_after_days === undefined) return false;
    const dd = dealDays(d); return dd !== null && dd > sc.stuck_after_days;
  }
  function changesInPeriod() {
    const start = periodStart(state.period, nowMs(), tz()); const end = nowMs();
    return (state.payload.stage_changes || []).filter((c) => { const t = parseT(c.occurred_at); return t >= start && t <= end; });
  }
  function dealById() {
    if (!state._dealIdx) state._dealIdx = Object.fromEntries((state.payload.deals || []).map((d) => [d.id, d]));
    return state._dealIdx;
  }

  // transition metric: distinct deals moved from->to in period / distinct deals that left `from` in period
  function transitionStats(pairs) {
    const ch = changesInPeriod();
    const moved = uniq(ch.filter((c) => pairs.some(([f, t]) => c.from_stage === f && c.to_stage === t)).map((c) => c.deal_id));
    const froms = uniq(pairs.map((p) => p[0]));
    const exits = uniq(ch.filter((c) => froms.includes(c.from_stage) && c.from_stage !== c.to_stage).map((c) => c.deal_id));
    const events = ch.filter((c) => pairs.some(([f, t]) => c.from_stage === f && c.to_stage === t));
    const idx = dealById();
    const hasVal = moved.some((id) => idx[id] && idx[id].value);
    const value = hasVal ? moved.reduce((s, id) => s + ((idx[id] && idx[id].value) || 0), 0) : null;
    return { moved: moved.length, exits: exits.length, rate: exits.length ? moved.length / exits.length : null, moved_ids: moved, events, value };
  }
  function edgeStats(edge) {
    const m = edge.metric || { type: 'none' };
    if (m.type === 'transition') return transitionStats([[m.from_stage, m.to_stage]]);
    if (m.type === 'transitions') return transitionStats(m.transitions);
    return null;
  }
  function stageStats(stage) {
    const deals = (state.payload.deals || []).filter((d) => d.stage === stage);
    const days = deals.map(dealDays).filter((x) => x !== null);
    const ch = changesInPeriod();
    return {
      deals,
      count: deals.length,
      value: deals.some((d) => d.value) ? deals.reduce((s, d) => s + (d.value || 0), 0) : null,
      avg_days: days.length ? days.reduce((a, b) => a + b, 0) / days.length : null,
      stuck: deals.filter(isStuck).length,
      entered: uniq(ch.filter((c) => c.to_stage === stage && c.from_stage !== stage).map((c) => c.deal_id)).length,
      left: uniq(ch.filter((c) => c.from_stage === stage && c.to_stage !== stage).map((c) => c.deal_id)).length,
    };
  }
  function attrStats(metric) {
    const f = metric.field; const vals = metric.values || [];
    let deals = (state.payload.deals || []).filter((d) => vals.includes(d[f]));
    if (metric.scope === 'period') {
      const start = periodStart(state.period, nowMs(), tz());
      deals = deals.filter((d) => parseT(d.created_at) >= start);
    }
    return { deals, count: deals.length, value: deals.some((d) => d.value) ? deals.reduce((s, d) => s + (d.value || 0), 0) : null };
  }
  function nodeStats(node) {
    const m = node.metric || { type: 'none' };
    if (m.type === 'stage') return Object.assign({ kind: 'stage', stage: m.stage }, stageStats(m.stage));
    if (m.type === 'attribute') return Object.assign({ kind: 'attribute' }, attrStats(m));
    if (m.type === 'transitions') {
      const t = transitionStats(m.transitions); const idx = dealById();
      return { kind: 'transitions', count: t.moved, deals: t.moved_ids.map((id) => idx[id]).filter(Boolean), events: t.events, value: t.value, stats: t };
    }
    if (m.type === 'transition') return nodeStats({ metric: { type: 'transitions', transitions: [[m.from_stage, m.to_stage]] } });
    return { kind: 'none', count: null, deals: [] };
  }

  function headline() {
    const h = cfg().headline || {};
    const deals = state.payload.deals || [];
    const pipeStages = h.pipeline_stages || [];
    const pipe = deals.filter((d) => pipeStages.includes(d.stage));
    const ch = changesInPeriod();
    const won = uniq(ch.filter((c) => (h.won_stages || []).includes(c.to_stage) && !(h.won_stages || []).includes(c.from_stage)).map((c) => c.deal_id));
    const lost = uniq(ch.filter((c) => (h.lost_stages || []).includes(c.to_stage)).map((c) => c.deal_id));
    const start = periodStart(state.period, nowMs(), tz());
    let newLeads;
    if (h.new_leads === 'entered_lead_stage') {
      newLeads = uniq(ch.filter((c) => c.to_stage === (h.lead_stage || 'Target list') && !c.from_stage).map((c) => c.deal_id)).length;
    } else {
      newLeads = deals.filter((d) => { const t = parseT(d.created_at); return !isNaN(t) && t >= start && t <= nowMs(); }).length;
    }
    const denom = won.length + lost.length;
    return {
      pipeline_value: pipe.reduce((s, d) => s + (d.value || 0), 0), pipeline_deals: pipe.length,
      win_rate: denom ? won.length / denom : null, wins: won.length, losses: lost.length,
      new_leads: newLeads,
    };
  }

  // ---------------------------------------------------------------- theme
  function applyTheme() {
    const b = state.payload.branding || {};
    const c = b.colors || {};
    const r = document.documentElement.style;
    const map = { primary: '--primary', ink: '--ink', paper: '--paper', background: '--bg', header_bg: '--header-bg', header_fg: '--header-fg', muted: '--muted', primary_contrast: '--primary-contrast', primary_ink: '--primary-ink', caption: '--caption' };
    for (const [k, v] of Object.entries(map)) if (c[k]) r.setProperty(v, c[k]);
    if (b.font_family) r.setProperty('--font', b.font_family);
    if (b.font_css_url) { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = b.font_css_url; document.head.appendChild(l); }
    const name = b.name || (state.payload.client && state.payload.client.display_name) || '';
    document.title = (b.dashboard_title || 'Sales lifecycle') + (name ? ' · ' + name : '');
    const logo = $('logo');
    if (b.logo) { logo.src = b.logo; logo.alt = b.logo_alt || name; logo.hidden = false; $('brand-name').hidden = true; }
    else { $('brand-name').textContent = name; }
    $('brand-title').textContent = b.dashboard_title || 'Sales lifecycle';
    $('sample-badge').hidden = !state.payload.sample;
  }
  function roleStyle(role) {
    const roles = ((state.payload.branding || {}).roles) || {};
    return roles[role] || { bg: '#E7E5E4', fg: '#1C1917', border: '#D6D3D1' };
  }
  function arrowColor(type) {
    const a = ((state.payload.branding || {}).arrows) || {};
    return a[type] || a.happy || '#3D7A45';
  }

  // ---------------------------------------------------------------- header
  function renderPeriods() {
    const box = $('periods'); box.innerHTML = '';
    const periods = cfg().periods || [{ id: '30d', label: '30 days' }, { id: '90d', label: '90 days' }, { id: 'ytd', label: 'YTD' }];
    for (const p of periods) {
      const b = document.createElement('button');
      b.type = 'button'; b.setAttribute('role', 'radio'); b.dataset.period = p.id;
      b.setAttribute('aria-checked', String(p.id === state.period));
      b.textContent = p.label;
      b.addEventListener('click', () => setPeriod(p.id));
      box.appendChild(b);
    }
  }
  function setPeriod(id) {
    state.period = id;
    for (const b of $('periods').querySelectorAll('button')) b.setAttribute('aria-checked', String(b.dataset.period === id));
    renderChart(); renderFunnel(); renderKpis();
    if (state.view === 'tasks') renderTasks();
    if (state.selection) renderDrawer();
    const u = new URL(location.href); u.searchParams.set('period', id); history.replaceState(null, '', u);
  }
  function periodLabel() {
    const p = (cfg().periods || []).find((x) => x.id === state.period);
    return p ? p.label : state.period;
  }
  function renderKpis() {
    const h = headline(); const cur = cfg().currency || 'USD'; const pl = periodLabel().toLowerCase();
    const items = [
      ['Pipeline value', money(h.pipeline_value, cur, true), 'Open pipeline now · ' + h.pipeline_deals + ' deals'],
      ['Win rate', pct(h.win_rate), h.wins + ' won · ' + h.losses + ' lost · ' + pl],
      ['New leads', num(h.new_leads), 'Deals created · ' + pl],
    ];
    $('kpis').innerHTML = items.map(([k, v, t]) => `<div class="kpi" title="${esc(t)}"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');
  }

  // ---------------------------------------------------------------- chart
  function rawLayout() { return cfg().layout || { canvas: { width: 1560, height: 944 }, nodes: [], edges: [] }; }
  function layout() { return Ops.applyLayout(rawLayout(), state.ops || Ops.emptyOps()); }
  function ops() { return state.ops || Ops.emptyOps(); }

  function textWidth(str, size, weight) {
    const c = textWidth._c || (textWidth._c = document.createElement('canvas').getContext('2d'));
    c.font = `${weight || 500} ${size}px ${getComputedStyle(document.body).fontFamily}`;
    return c.measureText(str).width;
  }

  function roundedPath(points, r) {
    if (points.length < 2) return '';
    let d = `M${points[0][0]},${points[0][1]}`;
    for (let i = 1; i < points.length - 1; i++) {
      const [x0, y0] = points[i - 1], [x1, y1] = points[i], [x2, y2] = points[i + 1];
      const l1 = Math.hypot(x1 - x0, y1 - y0), l2 = Math.hypot(x2 - x1, y2 - y1);
      const rr = Math.min(r, l1 / 2, l2 / 2);
      const ax = x1 - ((x1 - x0) / (l1 || 1)) * rr, ay = y1 - ((y1 - y0) / (l1 || 1)) * rr;
      const bx = x1 + ((x2 - x1) / (l2 || 1)) * rr, by = y1 + ((y2 - y1) / (l2 || 1)) * rr;
      d += ` L${ax},${ay} Q${x1},${y1} ${bx},${by}`;
    }
    const e = points[points.length - 1];
    d += ` L${e[0]},${e[1]}`;
    return d;
  }

  function renderChart() {
    const svg = $('chart'); svg.innerHTML = '';
    const L = layout(); const W = L.canvas.width, H = L.canvas.height;
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svgEl('title', {}, svg).textContent = 'Sales process flowchart with live counts and conversion rates';

    const defs = svgEl('defs', {}, svg);
    const types = uniq((L.edges || []).map((e) => e.type).concat(['happy']));
    for (const t of types) {
      const m = svgEl('marker', { id: 'arrow-' + t, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' }, defs);
      svgEl('path', { d: 'M0,0.6 L10,5 L0,9.4 z', fill: arrowColor(t) }, m);
    }
    const sh = svgEl('filter', { id: 'soft-shadow', x: '-10%', y: '-10%', width: '120%', height: '140%' }, defs);
    svgEl('feDropShadow', { dx: 0, dy: 2, stdDeviation: 3, 'flood-color': '#000', 'flood-opacity': 0.10 }, sh);

    const gEdges = svgEl('g', { class: 'edges' }, svg);
    const gNodes = svgEl('g', { class: 'nodes' }, svg);
    const gLabels = svgEl('g', { class: 'labels' }, svg);
    const gAnn = svgEl('g', { class: 'annotations' }, svg);

    state.funnel = Ops.funnelFlags(L, edgeStats, stageStats);
    const hotEdges = new Set(state.funnel.map((f) => f.edge_id));
    const hotStages = new Set(state.funnel.map((f) => f.from_stage).filter(Boolean));
    for (const e of L.edges || []) drawEdge(e, gEdges, gLabels, hotEdges.has(e.id));
    for (const n of L.nodes || []) drawNode(n, gNodes, n.metric && n.metric.stage && hotStages.has(n.metric.stage));
    for (const a of L.annotations || []) {
      const t = svgEl('text', { x: a.x, y: a.y, class: 'caption', 'text-anchor': a.align === 'middle' ? 'middle' : a.align === 'end' ? 'end' : 'start' }, gAnn);
      t.textContent = a.text;
    }
    drawLegend(L, gAnn);
    fitChart();
  }

  function drawEdge(e, gEdges, gLabels, bottleneck) {
    const color = arrowColor(e.type);
    const dotted = e.type === 'loss' || e.type === 'churn';
    const d = roundedPath(e.points, 10);
    const stats = edgeStats(e);
    const interactive = !e.decorative && stats !== null;
    const g = svgEl('g', { class: 'edge' + (interactive ? '' : ' static') + (bottleneck ? ' is-bottleneck' : ''), 'data-id': e.id }, gEdges);
    if (interactive) {
      g.setAttribute('tabindex', '0'); g.setAttribute('role', 'button');
      g.setAttribute('aria-label', edgeAria(e, stats));
    }
    const line = svgEl('path', { d, class: 'line', stroke: color, 'stroke-width': 2.4, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }, g);
    if (dotted) line.setAttribute('stroke-dasharray', '2 7');
    if (e.arrow !== false) line.setAttribute('marker-end', `url(#arrow-${e.type})`);
    if (interactive) {
      svgEl('path', { d, class: 'hit' }, g);
      svgEl('path', { d, class: 'focus-ring' }, g);
    }
    if (e.label && (e.label_box || e.label_at || e.chip_at)) {
      const pill = drawPill(e, stats, gLabels);
      if (interactive) {
        pill.setAttribute('tabindex', '-1');
        pill.addEventListener('pointerenter', (ev) => { if (ev.pointerType !== 'touch') showEdgeTip(e, stats, pill); g.classList.add('is-hover'); });
        pill.addEventListener('pointerleave', () => { hideTip(); g.classList.remove('is-hover'); });
        pill.addEventListener('click', () => openEdge(e));
        g.addEventListener('pointerenter', () => pill.classList.add('is-hover'));
        g.addEventListener('pointerleave', () => pill.classList.remove('is-hover'));
      }
    }
    if (interactive) {
      g.addEventListener('pointerenter', (ev) => { if (ev.pointerType !== 'touch') showEdgeTip(e, stats, g); });
      g.addEventListener('pointerleave', hideTip);
      g.addEventListener('focus', () => showEdgeTip(e, stats, g));
      g.addEventListener('blur', hideTip);
      g.addEventListener('click', () => openEdge(e));
      g.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openEdge(e); } });
    }
    if (state.selection && state.selection.kind === 'edge' && state.selection.id === e.id) g.classList.add('is-selected');
  }

  function labelLines(label) { return Array.isArray(label) ? label : [label]; }

  function drawPill(e, stats, parent) {
    const m = e.metric || {};
    const hasRate = stats !== null && m.type !== 'none' && e.label_layout !== 'label-only';
    const rateTxt = hasRate ? pct(stats.rate) : null;
    const lines = labelLines(e.label);
    const nameSize = 12.5, rateSize = 14.5, lh = 15;
    const nameW = Math.max(...lines.map((l) => textWidth(l, nameSize, 500)));
    const rateW = hasRate ? textWidth(rateTxt, rateSize, 750) : 0;
    const box = e.label_box || (e.label_at ? [e.label_at[0], e.label_at[1], e.label_at[0] + nameW, e.label_at[1] + lh] : [0, 0, nameW, lh]);
    const anchor = e.label_anchor || 'start';
    const g = svgEl('g', { class: 'pill' + (hasRate ? '' : ' label-only'), 'data-edge': e.id }, parent);
    const color = arrowColor(e.type);
    if (e.label_layout === 'chip' && (hasRate || e.chip_name)) {
      // Compact pill: the rate, then the KPI name in smaller type when there is room for it.
      const noRate = !hasRate || rateTxt === '—';
      const nameTxt = labelLines(e.label).join(' ');
      const showName = !!e.chip_name || noRate;   // no data in the period: show the KPI name instead of a bare dash
      const nmSize = 11.5, nmW = showName ? textWidth(nameTxt, nmSize, 500) : 0;
      const gap = showName && !noRate ? 5 : 0;
      const rW = noRate ? 0 : rateW;
      const cw = 14 + rW + gap + nmW, chH = 22;
      const [ccx, ccy] = e.chip_at || [box[0], box[1]];
      g.setAttribute('transform', `translate(${ccx - cw / 2},${ccy - chH / 2})`);
      svgEl('rect', { x: 0, y: 0, width: cw, height: chH, rx: 11 }, g);
      let tx = 7;
      if (!noRate) {
        const r = svgEl('text', { x: tx, y: chH / 2 + 0.5, class: 'rate', 'font-size': 13, 'dominant-baseline': 'middle', fill: color }, g);
        r.textContent = rateTxt; tx += rW + gap;
      }
      if (showName) {
        const t = svgEl('text', { x: tx, y: chH / 2 + 0.5, class: 'kpi-name', 'font-size': nmSize, 'dominant-baseline': 'middle' }, g);
        t.textContent = nameTxt;
      }
      return g;
    }
    let x, y, w, h;
    if (hasRate && e.label_layout === 'stacked') {
      // KPI name lines exactly where the original flowchart put them; the rate sits just above.
      const halo = { stroke: 'var(--paper)', 'stroke-width': 5, 'paint-order': 'stroke', 'stroke-linejoin': 'round' };
      let ty = box[1];
      const cx = anchor === 'end' ? box[2] : anchor === 'middle' ? (box[0] + box[2]) / 2 : box[0];
      const ta = anchor === 'end' ? 'end' : anchor === 'middle' ? 'middle' : 'start';
      const r = svgEl('text', Object.assign({ x: cx, y: box[1] - 4, class: 'rate', 'font-size': rateSize, 'text-anchor': ta, fill: color }, halo), g);
      r.textContent = rateTxt;
      lines.forEach((ln) => {
        const t = svgEl('text', Object.assign({ x: cx, y: ty + lh * 0.78, class: 'kpi-name', 'font-size': nameSize, 'text-anchor': ta }, halo), g);
        t.textContent = ln; ty += lh;
      });
      return g;
    }
    const padX = 7, padY = 4, gap = 6;
    w = padX * 2 + nameW + (hasRate ? rateW + gap : 0);
    h = padY * 2 + Math.max(lines.length * lh, hasRate ? rateSize : 0) + 2;
    if (anchor === 'end') x = box[2] - w;
    else if (anchor === 'middle') x = (box[0] + box[2]) / 2 - w / 2;
    else x = box[0];
    y = (box[1] + box[3]) / 2 - h / 2;
    if (e.label_shift) { x += e.label_shift[0] || 0; y += e.label_shift[1] || 0; }
    g.setAttribute('transform', `translate(${x},${y})`);
    svgEl('rect', { x: 0, y: 0, width: w, height: h, rx: 7 }, g);
    let tx = padX;
    if (hasRate) {
      const r = svgEl('text', { x: tx, y: h / 2 + 0.5, class: 'rate', 'font-size': rateSize, 'dominant-baseline': 'middle', fill: color }, g);
      r.textContent = rateTxt; tx += rateW + gap;
    }
    const blockH = lines.length * lh;
    lines.forEach((ln, i) => {
      const t = svgEl('text', { x: tx, y: h / 2 - blockH / 2 + lh * i + lh * 0.76, class: 'kpi-name', 'font-size': nameSize }, g);
      t.textContent = ln;
    });
    return g;
  }

  function drawMessageMark(n, fg, parent) {
    // 11px mark in the bottom-left corner. Top-right is the stuck badge, the
    // right side is the deal count, and left-aligned labels sit above this corner.
    const size = 11;
    const x = n.x + 6;
    const y = n.y + n.h - size - 4;
    const g = svgEl('g', {
      class: 'msg-mark',
      transform: `translate(${x},${y})`,
      fill: 'none',
      stroke: fg,
      'stroke-width': 1.25,
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      opacity: 0.72,
      'pointer-events': 'none',
      'aria-hidden': 'true',
    }, parent);
    svgEl('rect', { x: 0.4, y: 1.5, width: 10.2, height: 7.6, rx: 1.25 }, g);
    svgEl('path', { d: 'M0.9 2.2 L5.5 6.3 L10.1 2.2' }, g);
  }

  function drawNode(n, parent, bottleneck) {
    const st = roleStyle(n.role);
    const stats = nodeStats(n);
    const messages = Msg.nodeMessages(n);
    const settings = n.settings || Ops.defaultSettings(n);
    const interactive = stats.kind !== 'none' || messages.length > 0 || !!n.settings;
    const g = svgEl('g', { class: 'node' + (interactive ? '' : ' static') + (bottleneck ? ' is-bottleneck' : ''), 'data-id': n.id }, parent);
    if (interactive) { g.setAttribute('tabindex', '0'); g.setAttribute('role', 'button'); g.setAttribute('aria-label', nodeAria(n, stats)); }
    svgEl('rect', { x: n.x, y: n.y, width: n.w, height: n.h, rx: 12, class: 'box', fill: st.bg, stroke: st.border || st.bg, 'stroke-width': 1.2, filter: 'url(#soft-shadow)' }, g);
    svgEl('rect', { x: n.x - 4, y: n.y - 4, width: n.w + 8, height: n.h + 8, rx: 15, class: 'sel-ring' }, g);
    svgEl('rect', { x: n.x - 4, y: n.y - 4, width: n.w + 8, height: n.h + 8, rx: 15, class: 'focus-ring' }, g);

    const lines = n.lines || [n.label || n.id];
    const hasCount = stats.count !== null && stats.count !== undefined;
    const countTxt = hasCount ? String(stats.count) : '';
    const countSize = n.h >= 56 ? 30 : 27;
    const countW = hasCount ? textWidth(countTxt, countSize, 750) : 0;
    const padX = n.w < 180 ? 10 : 14;
    const gapTC = 12; // gap between text block and count
    const mode = n.align || 'left'; // left | center (label centred in the box, count at right) | group (label+count centred together) | split
    let labelSize = 15.5, subSize = 12;
    const textW = (ls, ss) => Math.max(...lines.map((l, i) => textWidth(l, i === 0 ? ls : ss, i === 0 ? 650 : 500)));
    let avail;
    if (!hasCount) avail = n.w - padX * 2;
    else if (mode === 'center') avail = n.w - 2 * (padX + countW + gapTC); // symmetric reservation keeps the label centred
    else avail = n.w - padX * 2 - countW - gapTC;
    let guard = 0;
    while (textW(labelSize, subSize) > avail && labelSize > 10.5 && guard++ < 14) { labelSize -= 0.5; subSize = Math.max(9.5, subSize - 0.35); }
    const tw = textW(labelSize, subSize);

    const cy = n.y + n.h / 2;
    const gapLS = 3.5;
    const totalH = labelSize + (lines.length - 1) * (subSize + gapLS);
    let top = cy - totalH / 2;
    let anchor = 'start', tx;
    if (!hasCount || mode === 'center') { anchor = 'middle'; tx = n.x + n.w / 2; }
    else if (mode === 'group') {
      const groupW = tw + countW + gapTC + 8;
      tx = n.x + (n.w - groupW) / 2; anchor = 'start';
    } else { tx = n.x + padX; }
    lines.forEach((ln, i) => {
      const size = i === 0 ? labelSize : subSize;
      const baseline = top + size * 0.8;
      const t = svgEl('text', { x: tx, y: baseline, 'font-size': size.toFixed(1), class: i === 0 ? 'label' : 'sub', fill: st.fg, 'text-anchor': anchor }, g);
      if (i === 0) t.setAttribute('font-weight', '650');
      t.textContent = ln;
      top += size + gapLS;
    });
    if (hasCount) {
      let cx = n.x + n.w - padX;
      if (mode === 'group') cx = tx + tw + gapTC + 8 + countW;
      const c = svgEl('text', { x: cx, y: cy + 1, 'font-size': countSize, class: 'count', fill: st.fg, 'text-anchor': 'end', 'dominant-baseline': 'middle' }, g);
      c.textContent = countTxt;
    }
    if (stats.kind === 'stage' && stats.stuck > 0) {
      const r = 9.5; const bx = n.x + n.w - 1, by = n.y + 1;
      const bg = svgEl('g', { class: 'stuck-badge' }, g);
      svgEl('circle', { cx: bx, cy: by, r, fill: '#FFFFFF', stroke: '#B91C1C', 'stroke-width': 1.6 }, bg);
      const t = svgEl('text', { x: bx, y: by + 0.5, 'font-size': 11, 'font-weight': 750, fill: '#B91C1C', 'text-anchor': 'middle', 'dominant-baseline': 'middle' }, bg);
      t.textContent = String(stats.stuck);
      svgEl('title', {}, bg).textContent = `${stats.stuck} stuck (over ${stageCfg(n.metric.stage).stuck_after_days} days in stage)`;
    }
    if (messages.length) drawMessageMark(n, st.fg, g);
    if (settings.kind === 'ai_voice') {
      const cap = svgEl('text', { x: n.x + n.w - 8, y: n.y + n.h - 8, 'font-size': 10, 'text-anchor': 'end', fill: st.fg, opacity: 0.8 }, g);
      cap.textContent = (settings.test_share_pct == null ? 20 : settings.test_share_pct) + '% test';
    }
    if (interactive) {
      g.addEventListener('pointerenter', (ev) => { if (ev.pointerType !== 'touch') showNodeTip(n, stats, g); });
      g.addEventListener('pointerleave', hideTip);
      g.addEventListener('focus', () => showNodeTip(n, stats, g));
      g.addEventListener('blur', hideTip);
      g.addEventListener('click', () => openNode(n));
      g.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openNode(n); } });
    }
    if (state.selection && state.selection.kind === 'node' && state.selection.id === n.id) g.classList.add('is-selected');
  }

  function drawLegend(L, parent) {
    if (!L.legend || !L.legend.length) return;
    let [x, y] = L.legend_at || [40, L.canvas.height - 22];
    for (const it of L.legend) {
      const st = roleStyle(it.role);
      svgEl('rect', { x, y: y - 11, width: 18, height: 13, rx: 3, fill: st.bg, stroke: st.border || st.bg }, parent);
      const t = svgEl('text', { x: x + 26, y, class: 'legend-text', 'font-size': 13, fill: '#44403C', 'dominant-baseline': 'middle' }, parent);
      t.textContent = it.label;
      x += 26 + textWidth(it.label, 13, 400) + 26;
    }
    const a1 = svgEl('text', { x, y, 'font-size': 13, fill: '#44403C', 'dominant-baseline': 'middle' }, parent);
    a1.innerHTML = '';
    const l1 = svgEl('line', { x1: x, y1: y, x2: x + 30, y2: y, stroke: arrowColor('happy'), 'stroke-width': 2.4 }, parent);
    const t1 = svgEl('text', { x: x + 38, y, 'font-size': 13, fill: '#44403C', 'dominant-baseline': 'middle' }, parent); t1.textContent = 'Solid = happy path';
    const x2 = x + 38 + textWidth('Solid = happy path', 13) + 24;
    svgEl('line', { x1: x2, y1: y, x2: x2 + 30, y2: y, stroke: arrowColor('loss'), 'stroke-width': 2.4, 'stroke-dasharray': '2 6', 'stroke-linecap': 'round' }, parent);
    const t2 = svgEl('text', { x: x2 + 38, y, 'font-size': 13, fill: '#44403C', 'dominant-baseline': 'middle' }, parent); t2.textContent = 'Dotted = loss / churn';
  }

  function fitChart() {
    const svg = $('chart'); const wrap = $('chart-scroll');
    const L = layout(); const ratio = L.canvas.width / L.canvas.height;
    const cw = wrap.clientWidth, ch = wrap.clientHeight;
    const minW = 1080; // below this, text gets too small: scroll horizontally instead
    if (cw < minW) {
      svg.classList.add('is-scroll');
      svg.style.width = minW + 'px'; svg.style.height = (minW / ratio) + 'px';
      return;
    }
    svg.classList.remove('is-scroll');
    // fit inside the container preserving aspect ratio
    let w = cw, h = cw / ratio;
    if (h > ch) { h = ch; w = ch * ratio; }
    svg.style.width = Math.floor(w) + 'px'; svg.style.height = Math.floor(h) + 'px';
  }

  // ---------------------------------------------------------------- tooltips
  function nodeName(n) { return (n.lines || []).join(' · ').replace(/\s+/g, ' '); }
  function nodeAria(n, s) {
    const nMsg = Msg.nodeMessages(n).length;
    const tail = nMsg ? ` ${nMsg} message template${nMsg === 1 ? '' : 's'}.` : '';
    if (s.kind === 'stage') return `${nodeName(n)}: ${s.count} deals. Press Enter for the list.${tail}`;
    if (s.kind === 'none') return `${nodeName(n)}.${tail} Press Enter for details.`;
    return `${nodeName(n)}: ${s.count}. Press Enter for the list.${tail}`;
  }
  function edgeAria(e, s) { return `${e.label || 'Transition'}: ${pct(s.rate)}, ${s.moved} deals. Press Enter for the list.`; }

  function rows(list) { return list.filter((r) => r).map(([k, v, cls]) => `<dt>${esc(k)}</dt><dd${cls ? ` class="${cls}"` : ''}>${esc(v)}</dd>`).join(''); }

  function showNodeTip(n, s, g) {
    const cur = cfg().currency || 'USD'; const pl = periodLabel().toLowerCase();
    const sc = s.kind === 'stage' ? stageCfg(s.stage) : null;
    let body = '';
    if (s.kind === 'stage') {
      body = rows([
        ['Deals now', num(s.count)],
        ['Value', money(s.value, cur, true)],
        ['Avg days in stage', s.avg_days === null ? '—' : num(s.avg_days, 1)],
        ['Stuck' + (sc && sc.stuck_after_days ? ` (> ${sc.stuck_after_days} d)` : ''), s.stuck ? num(s.stuck) : '0'],
        ['Entered · ' + pl, num(s.entered)],
        ['Left · ' + pl, num(s.left)],
      ]);
    } else if (s.kind === 'attribute') {
      const m = n.metric;
      body = rows([
        ['Deals', num(s.count)],
        ['Value', money(s.value, cur, true)],
      ]);
    } else if (s.kind === 'transitions') {
      body = rows([
        ['Deals · ' + pl, num(s.count)],
        ['Value', money(s.value, cur, true)],
      ]);
    }
    const note = (n.metric && n.metric.note) || '';
    const nMsg = Msg.nodeMessages(n).length;
    const msgFoot = nMsg ? `<p class="tt-foot">${nMsg} message template${nMsg === 1 ? '' : 's'} — click to view</p>` : '';
    tip(`<h3>${esc(nodeName(n))}</h3>${s.kind === 'stage' ? '<p class="tt-sub">Current stage snapshot</p>' : ''}<dl>${body}</dl><p class="tt-foot">${note ? esc(note) + ' · ' : ''}Click to list deals</p>${msgFoot}`, g);
  }
  function showEdgeTip(e, s, g) {
    const cur = cfg().currency || 'USD'; const pl = periodLabel().toLowerCase();
    const m = e.metric || {};
    let title = e.label || 'Transition';
    let sub = '';
    if (m.type === 'transition') sub = `${m.from_stage} → ${m.to_stage}`;
    else if (m.type === 'transitions') sub = m.transitions.map(([f, t]) => `${f} → ${t}`).join(' · ');
    let body;
    if (s && m.type !== 'none') {
      body = rows([
        ['Conversion · ' + pl, pct(s.rate), 'accent'],
        ['Moved · ' + pl, `${num(s.moved)} of ${num(s.exits)} exits`],
        ['Value moved', money(s.value, cur, true)],
      ]);
    } else body = '';
    const note = m.note || '';
    tip(`<h3>${esc(title)}</h3>${sub ? `<p class="tt-sub">${esc(sub)}</p>` : ''}${body ? `<dl>${body}</dl>` : ''}<p class="tt-foot">${note ? esc(note) : 'Click to list the deals that made this move'}</p>`, g);
  }
  function tip(html, target) {
    const t = $('tooltip'); t.innerHTML = html; t.hidden = false;
    const r = target.getBoundingClientRect();
    const tw = t.offsetWidth, th = t.offsetHeight;
    let x = r.left + r.width / 2 - tw / 2;
    let y = r.top - th - 10;
    if (y < 76) y = r.bottom + 10;
    x = Math.max(8, Math.min(window.innerWidth - tw - 8, x));
    t.style.left = x + 'px'; t.style.top = y + 'px';
  }
  function hideTip() { $('tooltip').hidden = true; }

  // ---------------------------------------------------------------- drawer
  function openNode(n) {
    state.selection = { kind: 'node', id: n.id };
    state.query = '';
    state.sort = { key: null, dir: 'desc' };
    const messages = Msg.sequenceMessages(n);
    const deals = (nodeStats(n).deals || []).length;
    state.drawerTab = messages.length && deals === 0 ? 'messages' : 'deals';
    state.messageId = messages.length ? messages[0].id : null;
    state.messageMode = 'template';
    state.dealId = null;
    state.editing = false;
    openDrawer();
  }
  function openEdge(e) {
    state.selection = { kind: 'edge', id: e.id };
    state.query = '';
    state.sort = { key: 'date', dir: 'desc' };
    state.drawerTab = 'deals';
    state.messageId = null;
    state.messageMode = 'template';
    state.dealId = null;
    state.editing = false;
    openDrawer();
  }

  function openDrawer() {
    hideTip();
    state.lastFocus = document.activeElement;
    $('drawer').hidden = false; $('scrim').hidden = false;
    renderDrawer(); markSelection();
    setTimeout(() => {
      if (state.drawerTab === 'messages' && !$('drawer-tabs').hidden) $('tab-messages').focus();
      else $('drawer-search').focus();
    }, 30);
  }
  function closeDrawer() {
    $('drawer').hidden = true; $('scrim').hidden = true;
    state.selection = null; markSelection();
    if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
  }
  function markSelection() {
    for (const el of document.querySelectorAll('.node, .edge')) el.classList.remove('is-selected');
    if (!state.selection) return;
    const el = document.querySelector(`.${state.selection.kind}[data-id="${CSS.escape(state.selection.id)}"]`);
    if (el) el.classList.add('is-selected');
  }

  function findNode(id) { return (layout().nodes || []).find((n) => n.id === id); }
  function findEdge(id) { return (layout().edges || []).find((e) => e.id === id); }

  function renderDrawer() {
    const sel = state.selection; if (!sel) return;
    const cur = cfg().currency || 'USD'; const pl = periodLabel();
    let title, eyebrow, sub = '', statsHtml = '', columns, rowsData;
    let messages = [];
    let dealCount = 0;
    if (sel.kind === 'node') {
      const n = findNode(sel.id); const s = nodeStats(n);
      messages = Msg.sequenceMessages(n);
      dealCount = (s.deals || []).length;
      title = nodeName(n);
      if (s.kind === 'stage') {
        eyebrow = 'Stage';
        sub = 'Deals currently in this stage';
        const sc = stageCfg(s.stage);
        statsHtml = statBlocks([['Deals', num(s.count)], ['Value', money(s.value, cur, true)], ['Avg days', s.avg_days === null ? '—' : num(s.avg_days, 1)], ['Stuck', num(s.stuck) + (sc && sc.stuck_after_days ? ` <small>&gt;${sc.stuck_after_days}d</small>` : '')]]);
        columns = dealColumns();
        rowsData = s.deals.map((d) => dealRow(d));
      } else {
        eyebrow = s.kind === 'transitions' ? 'Operating loop · ' + pl : 'Group';
        sub = (n.metric && n.metric.note) || '';
        statsHtml = statBlocks([['Deals', num(s.count)], ['Value', money(s.value, cur, true)]]);
        columns = dealColumns();
        rowsData = s.deals.map((d) => dealRow(d));
      }
    } else {
      const e = findEdge(sel.id); const s = edgeStats(e); const m = e.metric || {};
      eyebrow = 'Transition · ' + pl;
      title = e.label || 'Transition';
      sub = m.type === 'transition' ? `${m.from_stage} → ${m.to_stage}` : m.type === 'transitions' ? m.transitions.map(([f, t]) => `${f} → ${t}`).join(' · ') : '';
      if (s) statsHtml = statBlocks([['Conversion', pct(s.rate)], ['Moved', num(s.moved)], ['Exits from source', num(s.exits)], ['Value moved', money(s.value, cur, true)]]);
      columns = transitionColumns();
      const idx = dealById();
      rowsData = (s ? s.events : []).map((c) => transitionRow(c, idx[c.deal_id]));
    }
    $('drawer-eyebrow').textContent = eyebrow;
    $('drawer-title').textContent = title;
    $('drawer-sub').textContent = sub;
    $('drawer-stats').innerHTML = statsHtml;
    renderTable(columns, rowsData);
    renderDealCard();
    renderNodeSettings(sel.kind === 'node' ? findNode(sel.id) : null, 'node-settings');
    syncDrawerTabs(dealCount, messages);
    if (messages.length && state.drawerTab === 'messages') renderMessagePanel(messages);
    else {
      $('msg-settings').hidden = true;
    }
  }

  function renderNodeSettings(node, targetId) {
    const box = $(targetId);
    if (!box) return;
    if (!node) { box.hidden = true; box.replaceChildren(); return; }
    const settings = node.settings || Ops.defaultSettings(node);
    const messages = Msg.nodeMessages(node);
    box.hidden = false;
    box.replaceChildren();
    const title = document.createElement('h3');
    title.textContent = 'Node settings';
    const note = document.createElement('p');
    if (!messages.length) {
      note.textContent = settings.kind === 'human' || settings.kind === 'decision'
        ? 'No message template. This step is handled by a person.'
        : 'No message template for this node.';
    } else if (settings.kind === 'ai_voice') {
      note.textContent = 'Optional AI voice pre-screen. Live dialing requires an external telephony/voice provider and is disabled.';
    } else {
      note.textContent = 'Choose manual or automated handling for this node. Outbound email stays draft-only.';
    }
    box.append(title, note);
    const row = document.createElement('div');
    row.className = 'settings-row';
    const handling = document.createElement('label');
    handling.className = 'field';
    handling.appendChild(document.createTextNode('Handling'));
    const select = document.createElement('select');
    select.disabled = !ops().can_edit;
    for (const value of ['manual', 'automated']) {
      const opt = document.createElement('option');
      opt.value = value; opt.textContent = value === 'manual' ? 'Manual' : 'Automated';
      if (settings.handling === value) opt.selected = true;
      select.appendChild(opt);
    }
    handling.appendChild(select);
    row.appendChild(handling);
    if (settings.kind === 'ai_voice') {
      const share = document.createElement('label');
      share.className = 'field';
      share.appendChild(document.createTextNode('Test share %'));
      const input = document.createElement('input');
      input.type = 'number'; input.min = '0'; input.max = '100'; input.step = '1';
      input.value = String(settings.test_share_pct == null ? 20 : settings.test_share_pct);
      input.disabled = !ops().can_edit;
      share.appendChild(input);
      row.appendChild(share);
      const dial = document.createElement('p');
      dial.textContent = 'Live dialing: off';
      row.appendChild(dial);
      if (ops().can_edit) {
        const save = document.createElement('button');
        save.type = 'button'; save.className = 'btn'; save.textContent = 'Save settings';
        save.addEventListener('click', () => saveNodeSettings(node.id, select.value, input.value));
        row.appendChild(save);
      }
    } else if (ops().can_edit) {
      const save = document.createElement('button');
      save.type = 'button'; save.className = 'btn'; save.textContent = 'Save settings';
      save.addEventListener('click', () => saveNodeSettings(node.id, select.value, null));
      row.appendChild(save);
    }
    box.appendChild(row);
  }

  function renderDealCard() {
    const card = $('deal-card');
    const wrap = $('deal-table-wrap');
    const deal = state.dealId ? dealById()[state.dealId] : null;
    const tools = document.querySelector('.drawer-tools');
    if (!deal) {
      card.hidden = true; card.replaceChildren();
      wrap.hidden = false;
      if (tools) tools.hidden = false;
      return;
    }
    wrap.hidden = true;
    if (tools) tools.hidden = true;
    card.hidden = false;
    card.replaceChildren();
    const back = document.createElement('button');
    back.type = 'button'; back.className = 'ghost-btn'; back.textContent = 'Back to list';
    back.style.color = 'var(--ink)'; back.style.borderColor = 'var(--line)';
    back.addEventListener('click', () => { state.dealId = null; renderDrawer(); });
    const title = document.createElement('h3');
    title.textContent = deal.name || deal.id;
    card.append(back, title);
    const dl = document.createElement('dl');
    const add = (k, v) => {
      if (v == null || v === '') return;
      const dt = document.createElement('dt'); dt.textContent = k;
      const dd = document.createElement('dd'); dd.textContent = String(v);
      dl.append(dt, dd);
    };
    add('Owner', Ops.ownerLabel(deal, ops()));
    add('Stage', deal.stage);
    add('Next step', deal.next_step);
    add('Contact', deal.contact_name);
    add('Title', deal.contact_title);
    add('Email', deal.contact_email);
    add('Phone', deal.contact_phone);
    add('Entry point', deal.recommended_entry);
    card.appendChild(dl);
    if (deal.stakeholder_roles && deal.stakeholder_roles.length) {
      const tags = document.createElement('div');
      Array.from(new Set(deal.stakeholder_roles)).forEach((role) => {
        const span = document.createElement('span');
        span.className = 'role-tag';
        span.textContent = role;
        tags.appendChild(span);
      });
      card.appendChild(tags);
    }
    (deal.alt_contacts || []).forEach((alt) => {
      const p = document.createElement('p');
      p.textContent = 'Alt: ' + [alt.name, alt.title, alt.role, alt.email, alt.phone].filter(Boolean).join(' · ');
      card.appendChild(p);
    });
    const assign = document.createElement('div');
    assign.className = 'settings-row';
    const label = document.createElement('label');
    label.className = 'field';
    label.appendChild(document.createTextNode('Assign owner'));
    const select = document.createElement('select');
    const blank = document.createElement('option');
    blank.value = ''; blank.textContent = 'Unassigned';
    select.appendChild(blank);
    (ops().people || []).forEach((person) => {
      const opt = document.createElement('option');
      opt.value = person.id;
      opt.textContent = person.name || person.email;
      const current = Ops.ownershipMap(ops())[deal.id];
      if (current && current.owner_user_id === person.id) opt.selected = true;
      select.appendChild(opt);
    });
    const canAssign = !ops().preview ? (ops().can_edit || Ops.isMine(deal, ops()) || Ops.isUnassigned(deal, ops())) : true;
    select.disabled = !canAssign;
    select.addEventListener('change', () => assignLead(deal.id, select.value || null));
    label.appendChild(select);
    assign.appendChild(label);
    if (Ops.isUnassigned(deal, ops())) {
      const claim = document.createElement('button');
      claim.type = 'button'; claim.className = 'btn'; claim.textContent = 'Claim';
      claim.addEventListener('click', () => claimLead([deal.id]));
      assign.appendChild(claim);
    }
    card.appendChild(assign);
  }

  function setTabState(btn, on) {
    btn.setAttribute('aria-selected', on ? 'true' : 'false');
    btn.tabIndex = on ? 0 : -1;
  }

  function syncDrawerTabs(dealCount, messages) {
    const tabs = $('drawer-tabs');
    const dealsPanel = $('panel-deals');
    const msgPanel = $('panel-messages');
    const show = messages.length > 0;
    tabs.hidden = !show;
    if (!show) {
      state.drawerTab = 'deals';
      dealsPanel.hidden = false;
      msgPanel.hidden = true;
      dealsPanel.removeAttribute('role');
      dealsPanel.removeAttribute('aria-labelledby');
      return;
    }
    dealsPanel.setAttribute('role', 'tabpanel');
    dealsPanel.setAttribute('aria-labelledby', 'tab-deals');
    $('tab-deals').textContent = 'Deals (' + dealCount + ')';
    $('tab-messages').textContent = 'Messages (' + messages.length + ')';
    if (!messages.some((m) => m.id === state.messageId)) {
      state.messageId = messages[0].id;
      state.messageMode = 'template';
    }
    const dealsOn = state.drawerTab !== 'messages';
    setTabState($('tab-deals'), dealsOn);
    setTabState($('tab-messages'), !dealsOn);
    dealsPanel.hidden = !dealsOn;
    msgPanel.hidden = dealsOn;
    if (dealsOn) $('msg-scroll').replaceChildren();
  }

  function renderMessagePanel(messages) {
    const pills = $('msg-pills');
    const scroll = $('msg-scroll');
    const multi = messages.length > 1;
    pills.hidden = !multi;
    pills.replaceChildren();
    if (multi) {
      messages.forEach((m, i) => {
        const on = m.id === state.messageId;
        const b = document.createElement('button');
        b.type = 'button';
        b.setAttribute('role', 'tab');
        b.setAttribute('aria-selected', on ? 'true' : 'false');
        b.tabIndex = on ? 0 : -1;
        b.dataset.msgId = m.id;
        b.id = 'msg-tab-' + i;
        b.setAttribute('aria-controls', 'msg-card');
        b.textContent = m.label || m.id;
        b.title = m.label || m.id;
        b.addEventListener('click', () => {
          if (state.messageId !== m.id) state.messageMode = 'template';
          state.messageId = m.id;
          renderDrawer();
          const again = $('msg-pills').querySelector('[data-msg-id="' + CSS.escape(m.id) + '"]');
          if (again) again.focus();
        });
        pills.appendChild(b);
      });
    }
    const message = messages.find((m) => m.id === state.messageId) || messages[0];
    const index = Math.max(0, messages.findIndex((m) => m.id === message.id));
    const node = state.selection && state.selection.kind === 'node' ? findNode(state.selection.id) : null;
    renderNodeSettings(node, 'msg-settings');
    scroll.replaceChildren(renderMessageCard(message, multi ? 'msg-tab-' + index : '', node));
  }

  function renderMessageCard(message, labelledBy, node) {
    const samples = Msg.sampleMap(message);
    const mode = state.messageMode === 'example' && Msg.canPreview(message) ? 'example' : 'template';
    const card = document.createElement('article');
    card.className = 'msg-card';
    card.id = 'msg-card';
    if (labelledBy) {
      card.setAttribute('role', 'tabpanel');
      card.setAttribute('aria-labelledby', labelledBy);
    }

    const top = document.createElement('div');
    top.className = 'msg-card-top';
    const meta = document.createElement('div');
    meta.className = 'msg-meta';
    const badge = document.createElement('span');
    const channel = String(message.channel || '');
    badge.className = 'ch-badge' + (Msg.CHANNELS.indexOf(channel) >= 0 ? ' ' + channel : '');
    badge.textContent = Msg.CHANNEL_LABEL[channel] || channel || 'Message';
    const label = document.createElement('h3');
    label.className = 'msg-label';
    label.textContent = message.label || message.id || 'Message';
    const trigger = document.createElement('p');
    trigger.className = 'msg-trigger';
    trigger.textContent = message.trigger || '';
    meta.append(badge, label, trigger);
    if (message.touchpoint) {
      const touch = document.createElement('p');
      touch.className = 'msg-trigger';
      touch.textContent = 'Touchpoint ' + message.touchpoint + (message.day_offset != null ? ' · Day ' + message.day_offset : '');
      meta.appendChild(touch);
    }
    top.appendChild(meta);
    const active = document.createElement('label');
    active.className = 'msg-active';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = message.active !== false;
    box.disabled = !ops().can_edit;
    box.addEventListener('change', () => toggleTemplate(node, message, box.checked));
    active.append(box, document.createTextNode(message.active === false ? 'Inactive' : 'Active for this node'));
    top.appendChild(active);
    card.appendChild(top);

    if (state.editing && ops().can_edit) {
      card.appendChild(renderMessageEditor(node, message));
      return card;
    }

    if (message.subject) {
      const subject = document.createElement('div');
      subject.className = 'msg-subject';
      const k = document.createElement('span');
      k.className = 'k';
      k.textContent = 'Subject';
      const line = document.createElement('div');
      Msg.mountInline(line, message.subject, samples, mode);
      subject.append(k, line);
      card.appendChild(subject);
    }

    const body = document.createElement('div');
    body.className = 'msg-body';
    Msg.mountBody(body, message.body || '', samples, mode);
    card.appendChild(body);

    if (message.notes) {
      const notes = document.createElement('p');
      notes.className = 'msg-notes';
      notes.textContent = message.notes;
      card.appendChild(notes);
    }

    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    if (Msg.canPreview(message)) {
      const group = document.createElement('div');
      group.className = 'mode-toggle';
      group.setAttribute('role', 'group');
      group.setAttribute('aria-label', 'Preview');
      for (const [id, label] of [['template', 'Template'], ['example', 'Example']]) {
        const b = document.createElement('button');
        b.type = 'button';
        b.dataset.mode = id;
        b.textContent = label;
        b.setAttribute('aria-pressed', mode === id ? 'true' : 'false');
        b.addEventListener('click', () => {
          state.messageMode = id;
          renderDrawer();
          const again = $('msg-card') && $('msg-card').querySelector('[data-mode="' + id + '"]');
          if (again) again.focus();
        });
        group.appendChild(b);
      }
      actions.appendChild(group);
    }
    if (ops().can_edit) {
      const edit = document.createElement('button');
      edit.type = 'button';
      edit.className = 'msg-copy';
      edit.textContent = 'Edit';
      edit.addEventListener('click', () => { state.editing = true; renderDrawer(); });
      actions.appendChild(edit);
      if (message.overridden) {
        const reset = document.createElement('button');
        reset.type = 'button';
        reset.className = 'msg-copy';
        reset.textContent = 'Reset';
        reset.addEventListener('click', () => resetTemplate(node, message));
        actions.appendChild(reset);
      }
    }
    const copy = document.createElement('button');
    copy.type = 'button';
    copy.className = 'msg-copy';
    copy.textContent = 'Copy';
    copy.setAttribute('aria-live', 'polite');
    copy.addEventListener('click', () => copyMessage(message, mode, copy));
    actions.appendChild(copy);
    card.appendChild(actions);
    return card;
  }

  async function copyMessage(message, mode, button) {
    const text = Msg.copyPayload(message, mode);
    let ok = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch (e) { ok = false; }
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.left = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand('copy');
        ta.remove();
      } catch (e) { ok = false; }
    }
    button.textContent = ok ? 'Copied' : 'Copy failed';
    button.classList.toggle('is-copied', ok);
    setTimeout(() => {
      if (!button.isConnected) return;
      button.textContent = 'Copy';
      button.classList.remove('is-copied');
    }, 1600);
  }

  function onTabListKey(e) {
    const tabs = [...e.currentTarget.querySelectorAll('[role="tab"]')].filter((el) => !el.closest('[hidden]'));
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    let next = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = tabs[(i + 1) % tabs.length];
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = tabs[(i - 1 + tabs.length) % tabs.length];
    else if (e.key === 'Home') next = tabs[0];
    else if (e.key === 'End') next = tabs[tabs.length - 1];
    if (!next) return;
    e.preventDefault();
    next.focus();
    next.click();
  }

  function drawerFocusables() {
    return [...$('drawer').querySelectorAll('button, input, a[href], select, textarea')].filter((el) => !el.disabled && !el.closest('[hidden]'));
  }
  function statBlocks(items) {
    return items.map(([k, v]) => `<div class="stat"><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join('');
  }

  function dealColumns() {
    return [
      { key: 'name', label: 'Deal', type: 'text', w: '26%' },
      { key: 'owner', label: 'Owner', type: 'text', w: '14%' },
      { key: 'value', label: 'Value', type: 'num', cls: 'num', w: '12%' },
      { key: 'days', label: 'Days in stage', short: 'Days', type: 'num', cls: 'num', w: '16%' },
      { key: 'next_step', label: 'Next step', type: 'text', w: '20%' },
      { key: 'crm', label: '', type: 'none', w: '12%' },
    ];
  }
  function transitionColumns() {
    return [
      { key: 'name', label: 'Deal', type: 'text', w: '26%' },
      { key: 'owner', label: 'Owner', type: 'text', w: '14%' },
      { key: 'value', label: 'Value', type: 'num', cls: 'num', w: '12%' },
      { key: 'date', label: 'Moved on', type: 'date', w: '18%' },
      { key: 'to', label: 'Now in', type: 'text', w: '18%' },
      { key: 'crm', label: '', type: 'none', w: '12%' },
    ];
  }
  function dealRow(d) {
    const days = dealDays(d);
    return {
      id: d.id, name: d.name, owner: Ops.ownerLabel(d, ops()), unassigned: Ops.isUnassigned(d, ops()), mine: Ops.isMine(d, ops()),
      value: d.value, days: days === null ? null : Math.round(days),
      next_step: d.next_step || '', next_step_date: d.next_step_date, stuck: isStuck(d), crm_url: d.crm_url, stage: d.stage,
    };
  }
  function transitionRow(c, d) {
    return {
      id: d && d.id, name: (d && d.name) || c.deal_name || c.deal_id, owner: d ? Ops.ownerLabel(d, ops()) : '—',
      unassigned: d ? Ops.isUnassigned(d, ops()) : false, mine: d ? Ops.isMine(d, ops()) : false, value: d ? d.value : null,
      date: c.occurred_at, to: d ? d.stage : '', crm_url: d && d.crm_url, stuck: false,
    };
  }

  function renderTable(columns, data) {
    const table = $('drawer-table');
    const thead = table.querySelector('thead'); const tbody = table.querySelector('tbody');
    if (!state.sort.key) state.sort = { key: columns.find((c) => c.key === 'days') ? 'days' : 'date', dir: 'desc' };
    table.querySelector('colgroup')?.remove();
    const cg = document.createElement('colgroup');
    cg.innerHTML = columns.map((c) => `<col${c.w ? ` style="width:${c.w}"` : ''}>`).join('');
    table.insertBefore(cg, thead);
    thead.innerHTML = '<tr>' + columns.map((c) => {
      if (c.type === 'none') return `<th class="${c.cls || ''}"></th>`;
      const sorted = state.sort.key === c.key;
      const aria = sorted ? (state.sort.dir === 'asc' ? 'ascending' : 'descending') : 'none';
      return `<th class="${c.cls || ''}" aria-sort="${aria}"><button type="button" data-key="${c.key}">${c.short ? `<span class="lbl-long">${esc(c.label)}</span><span class="lbl-short">${esc(c.short)}</span>` : esc(c.label)}<span class="arrow" aria-hidden="true">${sorted ? (state.sort.dir === 'asc' ? '▲' : '▼') : '↕'}</span></button></th>`;
    }).join('') + '</tr>';
    for (const b of thead.querySelectorAll('button')) b.addEventListener('click', () => {
      const k = b.dataset.key;
      if (state.sort.key === k) state.sort.dir = state.sort.dir === 'asc' ? 'desc' : 'asc';
      else state.sort = { key: k, dir: (k === 'name' || k === 'owner' || k === 'next_step' || k === 'to') ? 'asc' : 'desc' };
      renderDrawer();
    });
    const q = state.query.trim().toLowerCase();
    let rowsF = data.filter((r) => !q || [r.name, r.owner, r.next_step, r.to, r.stage].some((v) => String(v || '').toLowerCase().includes(q)));
    const col = columns.find((c) => c.key === state.sort.key) || {};
    const dir = state.sort.dir === 'asc' ? 1 : -1;
    rowsF.sort((a, b) => {
      let va = a[state.sort.key], vb = b[state.sort.key];
      if (col.type === 'num') { va = va ?? -Infinity; vb = vb ?? -Infinity; return (va - vb) * dir; }
      if (col.type === 'date') { va = parseT(va) || 0; vb = parseT(vb) || 0; return (va - vb) * dir; }
      return String(va || '').localeCompare(String(vb || '')) * dir;
    });
    const cur = cfg().currency || 'USD';
    const crmLabel = cfg().crm_link_label || 'Open';
    tbody.innerHTML = rowsF.length ? rowsF.map((r) => `<tr data-deal-id="${esc(r.id || '')}" class="deal-row">` + columns.map((c) => {
      switch (c.key) {
        case 'name': return `<td class="name">${esc(r.name)}${r.stuck ? '<span class="stuck">stuck</span>' : ''}</td>`;
        case 'owner': return `<td><span class="owner-badge${r.unassigned ? ' is-open' : ''}${r.mine ? ' is-mine' : ''}">${esc(r.owner)}</span></td>`;
        case 'value': return `<td class="num">${r.value ? esc(money(r.value, cur, false)) : '<span class="muted">—</span>'}</td>`;
        case 'days': return `<td class="num">${r.days === null || r.days === undefined ? '—' : r.days}</td>`;
        case 'next_step': return `<td>${r.next_step ? esc(r.next_step) : '<span class="muted">—</span>'}${r.next_step_date ? `<div class="muted" style="font-size:11.5px">${esc(fmtDate(r.next_step_date, tz()))}</div>` : ''}</td>`;
        case 'date': return `<td>${esc(fmtDate(r.date, tz()))}</td>`;
        case 'to': return `<td>${esc(r.to || '—')}</td>`;
        case 'crm': return `<td class="num">${r.crm_url ? `<a class="crm" href="${esc(r.crm_url)}" target="_blank" rel="noopener noreferrer">${esc(crmLabel)} ↗</a>` : ''}</td>`;
        default: return '<td></td>';
      }
    }).join('') + '</tr>').join('') : `<tr><td colspan="${columns.length}" class="empty">No deals match.</td></tr>`;
    for (const tr of tbody.querySelectorAll('tr.deal-row')) {
      tr.addEventListener('click', (ev) => {
        if (ev.target.closest('a')) return;
        if (tr.dataset.dealId) { state.dealId = tr.dataset.dealId; renderDrawer(); }
      });
    }
    $('drawer-count').textContent = rowsF.length === data.length ? `${data.length} deal${data.length === 1 ? '' : 's'}` : `${rowsF.length} of ${data.length}`;
    const search = $('drawer-search');
    if (search.value !== state.query) search.value = state.query;
  }

  // ---------------------------------------------------------------- footer
  function fieldInput(label, value, tag) {
    const wrap = document.createElement('label');
    wrap.appendChild(document.createTextNode(label));
    const input = document.createElement(tag || 'input');
    if (tag === 'textarea') input.value = value || '';
    else input.value = value == null ? '' : String(value);
    wrap.appendChild(input);
    return { wrap, input };
  }

  function renderMessageEditor(node, message) {
    const form = document.createElement('form');
    form.className = 'msg-edit';
    const label = fieldInput('Label', message.label);
    const channel = document.createElement('label');
    channel.appendChild(document.createTextNode('Channel'));
    const select = document.createElement('select');
    Msg.CHANNELS.forEach((ch) => {
      const opt = document.createElement('option');
      opt.value = ch; opt.textContent = Msg.CHANNEL_LABEL[ch] || ch;
      if (message.channel === ch) opt.selected = true;
      select.appendChild(opt);
    });
    channel.appendChild(select);
    const trigger = fieldInput('Trigger', message.trigger);
    const touch = fieldInput('Touchpoint', message.touchpoint);
    touch.input.type = 'number'; touch.input.min = '1'; touch.input.max = '20';
    const day = fieldInput('Day offset', message.day_offset);
    day.input.type = 'number'; day.input.min = '0'; day.input.max = '365';
    const subject = fieldInput('Subject', message.subject);
    const body = fieldInput('Body', message.body, 'textarea');
    const notes = fieldInput('Notes', message.notes, 'textarea');
    form.append(label.wrap, channel, trigger.wrap, touch.wrap, day.wrap, subject.wrap, body.wrap, notes.wrap);
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const save = document.createElement('button');
    save.type = 'submit'; save.className = 'btn'; save.textContent = 'Save template';
    const cancel = document.createElement('button');
    cancel.type = 'button'; cancel.className = 'msg-copy'; cancel.textContent = 'Cancel';
    cancel.addEventListener('click', () => { state.editing = false; renderDrawer(); });
    actions.append(cancel, save);
    form.appendChild(actions);
    form.addEventListener('submit', (ev) => {
      ev.preventDefault();
      saveTemplate(node, {
        node_id: node.id,
        template_id: message.id,
        label: label.input.value,
        channel: select.value,
        trigger: trigger.input.value,
        touchpoint: touch.input.value,
        day_offset: day.input.value,
        subject: subject.input.value,
        body: body.input.value,
        notes: notes.input.value,
        active: message.active !== false,
      });
    });
    return form;
  }

  function upsertLocalTemplate(fields) {
    const list = ops().templates || [];
    const next = list.filter((row) => !(row.node_id === fields.node_id && (row.template_id || row.id) === fields.template_id));
    next.push(Object.assign({ overridden: true, id: fields.template_id }, fields));
    state.ops.templates = next;
  }

  async function saveTemplate(node, fields) {
    if (ops().preview) {
      upsertLocalTemplate(fields);
      state.editing = false;
      renderAll();
      return;
    }
    const r = await fetch(authPath('ops/templates'), {
      method: 'PUT', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(fields),
    });
    if (!r.ok) return;
    state.editing = false;
    await loadOps();
    renderAll();
  }

  async function toggleTemplate(node, message, active) {
    await saveTemplate(node, {
      node_id: node.id, template_id: message.id, label: message.label, channel: message.channel,
      trigger: message.trigger, touchpoint: message.touchpoint, day_offset: message.day_offset,
      subject: message.subject || '', body: message.body, notes: message.notes || '', active: active,
    });
  }

  async function resetTemplate(node, message) {
    if (ops().preview) {
      state.ops.templates = (ops().templates || []).filter((row) => !(row.node_id === node.id && (row.template_id || row.id) === message.id));
      renderAll();
      return;
    }
    await fetch(authPath('ops/templates/reset'), {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ node_id: node.id, template_id: message.id }),
    });
    await loadOps();
    renderAll();
  }

  async function saveNodeSettings(nodeId, handling, share) {
    const payload = { node_id: nodeId, handling: handling, live_dialing: false };
    if (share != null && share !== '') payload.test_share_pct = Number(share);
    if (ops().preview) {
      const list = (ops().node_settings || []).filter((row) => row.node_id !== nodeId);
      list.push(payload);
      state.ops.node_settings = list;
      renderAll();
      return;
    }
    const r = await fetch(authPath('ops/nodes'), {
      method: 'PUT', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      let data = {};
      try { data = await r.json(); } catch (e) { data = {}; }
      window.alert(data.message || 'Could not save settings.');
      return;
    }
    await loadOps();
    renderAll();
  }

  function setTasksNote(text, kind) {
    const note = $('tasks-note');
    note.hidden = !text;
    note.className = 'form-note' + (kind ? ' ' + kind : '');
    note.textContent = text || '';
  }

  async function claimLead(dealIds) {
    if (ops().preview) {
      const map = Ops.ownershipMap(ops());
      const viewer = ops().viewer;
      for (const id of dealIds) {
        const row = map[id];
        if (!row || !row.owner_user_id) {
          const next = (ops().ownership || []).filter((r) => r.deal_id !== id);
          next.push({ deal_id: id, owner_user_id: viewer.id, owner_email: viewer.email });
          state.ops.ownership = next;
          const deal = dealById()[id];
          setTasksNote('Claimed ' + ((deal && deal.name) || id) + '.', 'ok');
          renderAll();
          return;
        }
      }
      setTasksNote('That lead is already assigned.', 'error');
      return;
    }
    const r = await fetch(authPath('ops/leads/claim'), {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(dealIds.length === 1 ? { deal_id: dealIds[0] } : { deal_ids: dealIds }),
    });
    let data = {};
    try { data = await r.json(); } catch (e) { data = {}; }
    if (!r.ok) {
      setTasksNote(data.message || 'Could not claim that lead.', 'error');
      await loadOps();
      renderAll();
      return;
    }
    setTasksNote('Lead claimed.', 'ok');
    await loadOps();
    renderAll();
  }

  async function assignLead(dealId, ownerId) {
    if (ops().preview) {
      const next = (ops().ownership || []).filter((r) => r.deal_id !== dealId);
      const person = Ops.personById(ops(), ownerId);
      next.push({ deal_id: dealId, owner_user_id: ownerId, owner_email: person ? person.email : null });
      state.ops.ownership = next;
      renderAll();
      return;
    }
    const r = await fetch(authPath('ops/leads/assign'), {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ deal_id: dealId, owner_user_id: ownerId }),
    });
    if (!r.ok) {
      let data = {};
      try { data = await r.json(); } catch (e) { data = {}; }
      window.alert(data.message || 'Could not assign that lead.');
    }
    await loadOps();
    renderAll();
  }

  function renderFunnel() {
    const box = $('funnel-strip');
    const L = layout();
    const chips = [];
    Ops.happyPathEdges(L).forEach((edge) => {
      const stats = edgeStats(edge);
      if (!stats) return;
      const flag = (state.funnel || []).find((f) => f.edge_id === edge.id);
      const chip = document.createElement('span');
      chip.className = 'funnel-chip' + (flag ? ' is-alert' : '');
      const name = document.createElement('span');
      name.textContent = Array.isArray(edge.label) ? edge.label.join(' ') : (edge.label || edge.id);
      const rate = document.createElement('span');
      rate.className = 'rate';
      rate.textContent = pct(stats.rate);
      chip.append(name, rate);
      if (flag && flag.stalled) {
        const stuck = document.createElement('span');
        stuck.textContent = flag.stuck + ' stuck';
        chip.appendChild(stuck);
      }
      chips.push(chip);
    });
    box.replaceChildren(...chips);
    box.hidden = chips.length === 0 || state.view !== 'flow';
  }

  function taskRows(deals, open) {
    if (!deals.length) return '<tr><td colspan="4" class="empty">None right now.</td></tr>';
    return deals.map((d) => {
      const action = open
        ? `<button type="button" class="btn claim-btn" data-deal-id="${esc(d.id)}">Claim</button>`
        : `<span class="owner-badge is-mine">${esc(Ops.ownerLabel(d, ops()))}</span>`;
      return `<tr data-deal-id="${esc(d.id)}"><td class="name">${esc(d.name)}</td><td>${esc(d.stage)}</td><td>${esc(d.next_step || '—')}</td><td>${action}</td></tr>`;
    }).join('');
  }

  function renderTasks() {
    const deals = state.payload.deals || [];
    const mine = deals.filter((d) => Ops.isMine(d, ops()));
    const open = deals.filter((d) => Ops.isUnassigned(d, ops()));
    $('tasks-mine').querySelector('tbody').innerHTML = taskRows(mine, false);
    $('tasks-open').querySelector('tbody').innerHTML = taskRows(open, true);
    for (const btn of $('tasks-open').querySelectorAll('.claim-btn')) {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        claimLead([btn.dataset.dealId]);
      });
    }
    for (const tr of $('tasks-view').querySelectorAll('tr[data-deal-id]')) {
      tr.addEventListener('click', () => {
        const deal = dealById()[tr.dataset.dealId];
        if (!deal) return;
        const node = (layout().nodes || []).find((n) => n.metric && n.metric.stage === deal.stage);
        if (node) openNode(node);
        state.dealId = deal.id;
        renderDrawer();
      });
    }
  }

  function setView(view) {
    state.view = view;
    $('nav-flow').setAttribute('aria-current', view === 'flow' ? 'page' : 'false');
    $('nav-tasks').setAttribute('aria-current', view === 'tasks' ? 'page' : 'false');
    $('chart-scroll').hidden = view !== 'flow';
    $('tasks-view').hidden = view !== 'tasks';
    $('funnel-strip').hidden = view !== 'flow';
    if (view === 'tasks') renderTasks();
    else { renderChart(); renderFunnel(); }
  }

  function renderAll() {
    renderKpis();
    if (state.view === 'tasks') renderTasks();
    else { renderChart(); renderFunnel(); }
    renderFooter();
    if (state.selection) renderDrawer();
  }

  async function loadOps() {
    const fallback = (state.payload && state.payload.ops) ? state.payload.ops : Ops.emptyOps();
    try {
      const r = await fetch(authPath('ops'), { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (r.ok) {
        state.ops = await r.json();
        return;
      }
    } catch (e) { /* static preview has no auth service */ }
    state.ops = fallback;
    if (state.session && state.ops.preview) {
      state.ops.viewer = {
        id: state.session.id,
        email: state.session.email,
        role: state.session.role,
        name: state.session.email,
      };
      state.ops.can_edit = state.session.role === 'owner' || state.session.role === 'admin';
    }
  }

  function renderFooter() {
    const p = state.payload;
    const when = fmtDateTime(p.generated_at, tz());
    const src = p.source === 'static' ? 'static file' : p.source === 'sample' ? 'sample data' : 'n8n · Attio + event log';
    const unmapped = p.unmapped_stages && p.unmapped_stages.length ? ` · ${p.unmapped_stages.reduce((s, u) => s + u.count, 0)} deals in stages outside the process (${p.unmapped_stages.map((u) => u.stage).join(', ')})` : '';
    const stale = p.stale ? ` · STALE: ${p.stale_reason || 'live refresh failed'}, showing the last good data` : '';
    $('foot').innerHTML = `<span>Conversion on an arrow = deals that made that move ÷ deals that left the source stage, in the selected period. Stage counts are current.</span><span>Updated ${esc(when)} · ${esc(src)}${esc(unmapped)}${esc(stale)}</span>`;
  }

  // ---------------------------------------------------------------- session / team
  function setNote(text, kind) {
    const note = $('invite-note');
    note.hidden = !text;
    note.className = 'form-note' + (kind ? ' ' + kind : '');
    note.textContent = text || '';
  }
  async function loadSession() {
    try {
      const r = await fetch(authPath('me'), { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (!r.ok) return;
      const me = await r.json();
      state.session = me;
      const email = $('account-email');
      email.textContent = me.email || '';
      email.title = (me.email || '') + (me.role ? ' · ' + me.role : '');
      $('account').hidden = false;
      const canInvite = me.role === 'owner' || me.role === 'admin';
      $('invite-open').hidden = !canInvite;
      $('invite-form').hidden = !canInvite;
      if (me.org && me.org.name) $('team-sub').textContent = 'People who can open ' + me.org.name + '.';
    } catch (e) { /* static preview has no auth service */ }
  }
  async function signOut() {
    try {
      await fetch(authPath('logout'), { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' } });
    } catch (e) { /* still leave the page */ }
    location.href = authPath('login') + '?next=' + encodeURIComponent(location.pathname + location.search);
  }
  function openTeam() {
    if ($('drawer') && !$('drawer').hidden) closeDrawer();
    hideTip();
    $('team-drawer').hidden = false;
    $('team-scrim').hidden = false;
    setNote('');
    loadMembers();
    const email = $('invite-email');
    if (email && !email.hidden) setTimeout(() => email.focus(), 30);
  }
  function closeTeam() {
    $('team-drawer').hidden = true;
    $('team-scrim').hidden = true;
  }
  async function loadMembers() {
    const tbody = $('team-table').querySelector('tbody');
    tbody.innerHTML = '<tr><td colspan="2" class="empty">Loading…</td></tr>';
    try {
      const r = await fetch(authPath('members'), { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      const data = r.ok ? await r.json() : null;
      if (!r.ok) {
        tbody.innerHTML = '<tr><td colspan="2" class="empty">Only owners and admins can view teammates.</td></tr>';
        return;
      }
      const rows = (data && data.members) || [];
      tbody.innerHTML = rows.length ? rows.map((m) =>
        '<tr><td class="name">' + esc(m.email) + '</td><td><span class="role-pill">' + esc(m.role) + '</span></td></tr>'
      ).join('') : '<tr><td colspan="2" class="empty">No teammates yet.</td></tr>';
    } catch (e) {
      tbody.innerHTML = '<tr><td colspan="2" class="empty">Could not load teammates.</td></tr>';
    }
  }
  async function sendInvite(event) {
    event.preventDefault();
    const button = $('invite-send');
    const email = $('invite-email').value;
    const role = $('invite-role').value;
    button.disabled = true;
    setNote('Sending…');
    try {
      const r = await fetch(authPath('invite'), {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ email: email, role: role }),
      });
      let data = {};
      try { data = await r.json(); } catch (err) { data = {}; }
      if (!r.ok) {
        setNote(data.message || 'Could not send the invite.', 'error');
        return;
      }
      setNote('Invite sent to ' + (data.email || email) + '.', 'ok');
      $('invite-email').value = '';
      loadMembers();
    } catch (e) {
      setNote('Could not send the invite.', 'error');
    } finally {
      button.disabled = false;
    }
  }
  function bindAccount() {
    $('sign-out').addEventListener('click', signOut);
    $('invite-open').addEventListener('click', openTeam);
    $('team-close').addEventListener('click', closeTeam);
    $('team-scrim').addEventListener('click', closeTeam);
    $('invite-form').addEventListener('submit', sendInvite);
  }

  // ---------------------------------------------------------------- init
  function showState(msg) { const s = $('state'); s.textContent = msg; s.classList.add('show'); }
  function hideState() { $('state').classList.remove('show'); }

  async function init() {
    bindAccount();
    await loadSession();
    showState('Loading dashboard…');
    try {
      state.payload = await loadPayload();
    } catch (e) {
      if (e.code === 'unauthorized') return;
      showState(e.message); return;
    }
    hideState();
    const periods = cfg().periods || [{ id: '30d' }, { id: '90d' }, { id: 'ytd' }];
    const qp = new URLSearchParams(location.search).get('period');
    state.period = periods.some((p) => p.id === qp) ? qp : (cfg().default_period || periods[0].id);
    await loadOps();
    applyTheme(); renderPeriods(); renderKpis(); renderChart(); renderFunnel(); renderFooter();

    $('nav-flow').addEventListener('click', () => setView('flow'));
    $('nav-tasks').addEventListener('click', () => setView('tasks'));
    $('grab-lead').addEventListener('click', () => {
      const open = (state.payload.deals || []).filter((d) => Ops.isUnassigned(d, ops())).map((d) => d.id);
      if (!open.length) { setTasksNote('No unassigned leads.', 'error'); return; }
      claimLead(open);
    });
    $('drawer-close').addEventListener('click', closeDrawer);
    $('scrim').addEventListener('click', closeDrawer);
    $('drawer-search').addEventListener('input', (e) => { state.query = e.target.value; renderDrawer(); });
    $('tab-deals').addEventListener('click', () => { state.drawerTab = 'deals'; renderDrawer(); });
    $('tab-messages').addEventListener('click', () => { state.drawerTab = 'messages'; renderDrawer(); });
    $('drawer-tabs').addEventListener('keydown', onTabListKey);
    $('msg-pills').addEventListener('keydown', onTabListKey);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (!$('team-drawer').hidden) { closeTeam(); hideTip(); return; }
        if (!$('drawer').hidden) closeDrawer();
        hideTip();
      }
      if (e.key === 'Tab' && !$('drawer').hidden) {
        const f = drawerFocusables();
        const first = f[0], last = f[f.length - 1];
        if (!first) return;
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
    window.addEventListener('resize', () => { fitChart(); hideTip(); });
    $('chart-scroll').addEventListener('scroll', hideTip);
    window.ssDashboard = { state, setPeriod, setView, openNode: (id) => openNode(findNode(id)), openEdge: (id) => openEdge(findEdge(id)), headline, nodeStats, edgeStats, messages: Msg, ops: Ops };
  }
  init();
})();
