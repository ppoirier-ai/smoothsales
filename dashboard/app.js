/* smoothsales KPI dashboard (static single-page app, no build step).
 * Data: one JSON payload (schema_version 1) from ./api/data (n8n workflow 07, behind Caddy auth)
 * or ./data.json (static mode). ?data=<url> overrides. See dashboard/README.md. */
(function () {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const $ = (id) => document.getElementById(id);
  const DAY = 86400000;

  const state = {
    payload: null, period: null, selection: null, sort: { key: null, dir: 'desc' }, query: '',
    lastFocus: null,
  };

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
    if (v === null || v === undefined || isNaN(v)) return blank();
    try {
      return new Intl.NumberFormat(undefined, { style: 'currency', currency: cur || 'USD', maximumFractionDigits: compact && Math.abs(v) >= 1e6 ? 1 : 0, notation: compact ? 'compact' : 'standard' }).format(v);
    } catch (e) { return Math.round(v).toLocaleString(); }
  }
  function pct(x) { return x === null || x === undefined || isNaN(x) ? blank() : Math.round(x * 100) + '%'; }
  function num(x, d = 0) { return x === null || x === undefined || isNaN(x) ? blank() : Number(x).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }); }
  function fmtDate(s, zone) {
    const t = parseT(s); if (isNaN(t)) return blank();
    return new Intl.DateTimeFormat(undefined, { timeZone: zone, day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(t));
  }
  function fmtDateTime(s, zone) {
    const t = parseT(s); if (isNaN(t)) return blank();
    return new Intl.DateTimeFormat(undefined, { timeZone: zone, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(t));
  }

  // ---------------------------------------------------------------- data loading
  function clientFromPath() {
    const parts = location.pathname.split('/').filter(Boolean);
    const last = parts[parts.length - 1];
    if (last && /\.[a-z]+$/i.test(last)) parts.pop();
    return parts[parts.length - 1] || null;
  }
  async function fetchJSON(url) {
    const r = await fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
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
      try { return await fetchJSON('./api/data'); } catch (e) { errors.push(e.message); if (mode === 'api') throw e; }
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
  let themePack = null;
  function ka() { return document.documentElement.dataset.theme === 'kineticarc'; }
  function blank() { return ka() ? 'n/a' : '\u2014'; }
  function activeSurface() {
    const s = String(((state.payload || {}).branding || {}).surface || 'dark').toLowerCase();
    return s === 'light' ? 'light' : 'dark';
  }
  function labelOpts() {
    if (!ka() || !themePack || !themePack.chart) return {};
    const ch = themePack.chart;
    return {
      upper: !!ch.label_uppercase,
      trackingEm: ch.label_tracking_em || 0,
      family: (themePack.fonts && themePack.fonts.mono) || '"IBM Plex Mono", ui-monospace, monospace',
    };
  }
  function rateOpts() {
    if (!ka() || !themePack) return {};
    return { family: (themePack.fonts && themePack.fonts.display) || '"Space Grotesk", sans-serif', trackingEm: -0.03 };
  }
  function styleLabel(el, text) {
    const o = labelOpts();
    const s = o.upper ? String(text).toUpperCase() : String(text);
    el.textContent = s;
    if (o.family) el.setAttribute('font-family', o.family);
    if (o.trackingEm) el.setAttribute('letter-spacing', o.trackingEm + 'em');
    if (ka()) el.setAttribute('font-weight', '500');
  }
  function styleMark(el) {
    if (!ka()) return;
    el.setAttribute('font-family', (themePack.fonts && themePack.fonts.display) || '"Space Grotesk", sans-serif');
    el.setAttribute('font-weight', '700');
    el.setAttribute('letter-spacing', '-0.03em');
  }
  function loadStylesheet(href) {
    return new Promise((resolve, reject) => {
      const l = document.createElement('link');
      l.rel = 'stylesheet';
      l.href = href;
      l.onload = () => resolve();
      l.onerror = () => reject(new Error('Could not load ' + href));
      document.head.appendChild(l);
    });
  }
  function stripLayoutDashes(obj) {
    if (typeof obj === 'string') return obj.replace(/\s*\u2014\s*/g, ', ').replace(/\s*\u2013\s*/g, ' to ');
    if (Array.isArray(obj)) return obj.map(stripLayoutDashes);
    if (obj && typeof obj === 'object') {
      const out = {};
      for (const k of Object.keys(obj)) out[k] = stripLayoutDashes(obj[k]);
      return out;
    }
    return obj;
  }
  async function applyTheme() {
    const b = state.payload.branding || {};
    if (state.payload.sample) {
      const qs = new URLSearchParams(location.search).get('surface');
      if (qs === 'light' || qs === 'dark') b.surface = qs;
    }
    const theme = b.theme || 'default';
    const root = document.documentElement;
    if (theme === 'kineticarc') {
      root.dataset.theme = 'kineticarc';
      root.dataset.surface = activeSurface();
      const scheme = document.querySelector('meta[name="color-scheme"]');
      if (scheme) scheme.content = root.dataset.surface === 'light' ? 'light' : 'dark';
      await loadStylesheet('themes/kineticarc/theme.css');
      if (root.dataset.surface === 'light') await loadStylesheet('themes/kineticarc/theme-light.css');
      themePack = await fetchJSON('themes/kineticarc/theme.json');
      const fonts = themePack.fonts && themePack.fonts.css;
      if (fonts) {
        try {
          await loadStylesheet(fonts);
          if (document.fonts) {
            await document.fonts.ready;
            await Promise.all([
              document.fonts.load('700 56px "Space Grotesk"'),
              document.fonts.load('400 17px "IBM Plex Sans"'),
              document.fonts.load('500 13px "IBM Plex Mono"'),
            ]);
          }
        } catch (e) { /* the page still renders with the generic fallback stack */ }
      }
      if (state.payload.dashboard && state.payload.dashboard.layout) {
        state.payload.dashboard.layout = stripLayoutDashes(state.payload.dashboard.layout);
      }
    }
    const custom = b.customize === true;
    if (!ka() || custom) {
      const c = b.colors || {};
      const r = root.style;
      const map = { primary: '--primary', ink: '--ink', paper: '--paper', background: '--bg', header_bg: '--header-bg', header_fg: '--header-fg', muted: '--muted', primary_contrast: '--primary-contrast', primary_ink: '--primary-ink', caption: '--caption' };
      for (const [k, v] of Object.entries(map)) if (c[k]) r.setProperty(v, c[k]);
      if (b.font_family) r.setProperty('--font', b.font_family);
      if (b.font_css_url) await loadStylesheet(b.font_css_url);
    }
    const name = b.name || (state.payload.client && state.payload.client.display_name) || '';
    const title = b.dashboard_title || (ka() ? 'Pipeline counts.' : 'Sales lifecycle');
    document.title = title + (name ? ' · ' + name : '');
    const logo = $('logo');
    const packLogo = themePack && themePack.logo;
    let logoSrc = '';
    if (typeof b.logo === 'string' && b.logo) logoSrc = b.logo;
    else if (b.logo === undefined && packLogo) logoSrc = packLogo.lockup;
    if (logoSrc) {
      logo.src = logoSrc;
      logo.alt = b.logo_alt || name || 'KineticArc';
      logo.hidden = false;
      $('logo-wrap').hidden = false;
      $('brand-name').hidden = true;
    } else {
      $('brand-name').hidden = false;
      $('brand-name').textContent = name;
      $('logo-wrap').hidden = true;
    }
    const kicker = $('brand-kicker');
    if (ka()) {
      kicker.hidden = false;
      kicker.textContent = b.kicker || 'Sales';
    } else {
      kicker.hidden = true;
    }
    $('brand-title').textContent = title;
    $('sample-badge').hidden = !state.payload.sample;
    const mark = $('spec-mark');
    if (ka() && packLogo && packLogo.monogram) {
      mark.src = packLogo.monogram;
      mark.alt = '';
      mark.hidden = false;
    } else {
      mark.hidden = true;
    }
  }
  function surfacePack() {
    if (!themePack || !themePack.surfaces) return null;
    return themePack.surfaces[activeSurface()] || themePack.surfaces.dark || null;
  }
  function themeOwnsLook() {
    const b = (state.payload && state.payload.branding) || {};
    return ka() && b.customize !== true;
  }
  function roleStyle(role) {
    const roles = ((state.payload.branding || {}).roles) || {};
    if (!themeOwnsLook() && roles[role] && roles[role].bg) return roles[role];
    const pack = surfacePack();
    if (pack && pack.roles && pack.roles[role]) return pack.roles[role];
    if (roles[role] && roles[role].bg) return roles[role];
    return { bg: '#E7E5E4', fg: '#1C1917', border: '#D6D3D1' };
  }
  function markStyle(name) {
    const pack = surfacePack();
    return (pack && pack.marks && pack.marks[name]) || null;
  }
  function styleForNode(n) {
    const map = themeOwnsLook() && themePack && themePack.node_marks;
    if (map) {
      const stage = (n.metric && n.metric.stage) || '';
      const key = (stage && map.by_stage && map.by_stage[stage]) || (map.by_id && map.by_id[n.id]);
      const st = key && markStyle(key);
      if (st) return { style: st, mark: key };
    }
    return { style: roleStyle(n.role), mark: '' };
  }
  function arrowColor(type) {
    const a = ((state.payload.branding || {}).arrows) || {};
    if (!themeOwnsLook() && a[type]) return a[type];
    const pack = surfacePack();
    if (pack && pack.arrows && (pack.arrows[type] || pack.arrows.happy)) return pack.arrows[type] || pack.arrows.happy;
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
    renderChart(); renderKpis();
    if (state.selection) renderDrawer();
    const u = new URL(location.href); u.searchParams.set('period', id); history.replaceState(null, '', u);
  }
  function periodLabel() {
    const p = (cfg().periods || []).find((x) => x.id === state.period);
    return p ? p.label : state.period;
  }
  function renderKpis() {
    const h = headline(); const cur = cfg().currency || 'USD'; const pl = periodLabel().toLowerCase();
    const items = ka() ? [
      ['Pipeline value', money(h.pipeline_value, cur, true), 'Open pipeline value now. ' + h.pipeline_deals + ' deals.'],
      ['Win rate', pct(h.win_rate), h.wins + ' won and ' + h.losses + ' lost in this period.'],
      ['New leads', num(h.new_leads), 'Deals created in this period.'],
    ] : [
      ['Pipeline value', money(h.pipeline_value, cur, true), 'Open pipeline now · ' + h.pipeline_deals + ' deals'],
      ['Win rate', pct(h.win_rate), h.wins + ' won · ' + h.losses + ' lost · ' + pl],
      ['New leads', num(h.new_leads), 'Deals created · ' + pl],
    ];
    $('kpis').innerHTML = items.map(([k, v, t]) => `<div class="kpi" title="${esc(t)}"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');
  }

  // ---------------------------------------------------------------- chart
  function layout() { return cfg().layout || { canvas: { width: 1560, height: 944 }, nodes: [], edges: [] }; }

  function textWidth(str, size, weight, extra) {
    const o = extra || {};
    const s = o.upper ? String(str).toUpperCase() : String(str);
    const family = o.family || getComputedStyle(document.body).fontFamily;
    const c = textWidth._c || (textWidth._c = document.createElement('canvas').getContext('2d'));
    c.font = `${weight || 500} ${size}px ${family}`;
    let w = c.measureText(s).width;
    if (o.trackingEm) w += Math.max(0, s.length - 1) * o.trackingEm * size;
    return w;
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
    if (!ka()) {
      const sh = svgEl('filter', { id: 'soft-shadow', x: '-10%', y: '-10%', width: '120%', height: '140%' }, defs);
      svgEl('feDropShadow', { dx: 0, dy: 2, stdDeviation: 3, 'flood-color': '#000', 'flood-opacity': 0.10 }, sh);
    }

    const gEdges = svgEl('g', { class: 'edges' }, svg);
    const gNodes = svgEl('g', { class: 'nodes' }, svg);
    const gLabels = svgEl('g', { class: 'labels' }, svg);
    const gAnn = svgEl('g', { class: 'annotations' }, svg);

    for (const e of L.edges || []) drawEdge(e, gEdges, gLabels);
    for (const n of L.nodes || []) drawNode(n, gNodes);
    for (const a of L.annotations || []) {
      const t = svgEl('text', { x: a.x, y: a.y, class: 'caption', 'text-anchor': a.align === 'middle' ? 'middle' : a.align === 'end' ? 'end' : 'start' }, gAnn);
      styleLabel(t, a.text);
    }
    drawLegend(L, gAnn);
    fitChart();
  }

  function drawEdge(e, gEdges, gLabels) {
    const color = arrowColor(e.type);
    const dotted = e.type === 'loss' || e.type === 'churn';
    const bend = (themePack && themePack.chart && themePack.chart.path_radius) || 10;
    const d = roundedPath(e.points, ka() ? bend : 10);
    const stats = edgeStats(e);
    const interactive = !e.decorative && stats !== null;
    const g = svgEl('g', { class: 'edge' + (interactive ? '' : ' static'), 'data-id': e.id }, gEdges);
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
    const lo = labelOpts();
    const ro = rateOpts();
    const nameW = Math.max(...lines.map((l) => textWidth(l, nameSize, 500, lo)));
    const rateW = hasRate ? textWidth(rateTxt, rateSize, 750, ro) : 0;
    const box = e.label_box || (e.label_at ? [e.label_at[0], e.label_at[1], e.label_at[0] + nameW, e.label_at[1] + lh] : [0, 0, nameW, lh]);
    const anchor = e.label_anchor || 'start';
    const g = svgEl('g', { class: 'pill' + (hasRate ? '' : ' label-only'), 'data-edge': e.id }, parent);
    const color = arrowColor(e.type);
    if (e.label_layout === 'chip' && (hasRate || e.chip_name)) {
      // Compact pill: the rate, then the KPI name in smaller type when there is room for it.
      const noRate = !hasRate || rateTxt === blank();
      const nameTxt = labelLines(e.label).join(' ');
      const showName = !!e.chip_name || noRate;   // no data in the period: show the KPI name instead of a bare dash
      const nmSize = 11.5, nmW = showName ? textWidth(nameTxt, nmSize, 500, lo) : 0;
      const gap = showName && !noRate ? 5 : 0;
      const rW = noRate ? 0 : rateW;
      const cw = 14 + rW + gap + nmW, chH = ka() ? 24 : 22;
      const [ccx, ccy] = e.chip_at || [box[0], box[1]];
      g.setAttribute('transform', `translate(${ccx - cw / 2},${ccy - chH / 2})`);
      svgEl('rect', { x: 0, y: 0, width: cw, height: chH, rx: ka() ? chH / 2 : 11 }, g);
      let tx = 7;
      if (!noRate) {
        const r = svgEl('text', { x: tx, y: chH / 2 + 0.5, class: 'rate', 'font-size': 13, 'dominant-baseline': 'middle', fill: color }, g);
        styleMark(r);
        r.textContent = rateTxt; tx += rW + gap;
      }
      if (showName) {
        const t = svgEl('text', { x: tx, y: chH / 2 + 0.5, class: 'kpi-name', 'font-size': nmSize, 'dominant-baseline': 'middle' }, g);
        styleLabel(t, nameTxt);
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
      styleMark(r);
      r.textContent = rateTxt;
      lines.forEach((ln) => {
        const t = svgEl('text', Object.assign({ x: cx, y: ty + lh * 0.78, class: 'kpi-name', 'font-size': nameSize, 'text-anchor': ta }, halo), g);
        styleLabel(t, ln); ty += lh;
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
    svgEl('rect', { x: 0, y: 0, width: w, height: h, rx: ka() ? 2 : 7 }, g);
    let tx = padX;
    if (hasRate) {
      const r = svgEl('text', { x: tx, y: h / 2 + 0.5, class: 'rate', 'font-size': rateSize, 'dominant-baseline': 'middle', fill: color }, g);
      styleMark(r);
      r.textContent = rateTxt; tx += rateW + gap;
    }
    const blockH = lines.length * lh;
    lines.forEach((ln, i) => {
      const t = svgEl('text', { x: tx, y: h / 2 - blockH / 2 + lh * i + lh * 0.76, class: 'kpi-name', 'font-size': nameSize }, g);
      styleLabel(t, ln);
    });
    return g;
  }

  function drawNode(n, parent) {
    const picked = styleForNode(n);
    const st = picked.style;
    const stats = nodeStats(n);
    const interactive = stats.kind !== 'none';
    const g = svgEl('g', { class: 'node' + (interactive ? '' : ' static'), 'data-id': n.id }, parent);
    if (picked.mark) g.setAttribute('data-mark', picked.mark);
    if (interactive) { g.setAttribute('tabindex', '0'); g.setAttribute('role', 'button'); g.setAttribute('aria-label', nodeAria(n, stats)); }
    const nodeRx = ka() ? ((themePack.chart && themePack.chart.node_radius) || 2) : 12;
    const boxAttrs = { x: n.x, y: n.y, width: n.w, height: n.h, rx: nodeRx, class: 'box', fill: st.bg, stroke: st.border || st.bg, 'stroke-width': st.stroke || (ka() ? 1 : 1.2) };
    if (!ka()) boxAttrs.filter = 'url(#soft-shadow)';
    if (st.dash) boxAttrs['stroke-dasharray'] = st.dash;
    svgEl('rect', boxAttrs, g);
    svgEl('rect', { x: n.x - 4, y: n.y - 4, width: n.w + 8, height: n.h + 8, rx: ka() ? nodeRx : 15, class: 'sel-ring' }, g);
    svgEl('rect', { x: n.x - 4, y: n.y - 4, width: n.w + 8, height: n.h + 8, rx: ka() ? nodeRx : 15, class: 'focus-ring' }, g);

    const lines = n.lines || [n.label || n.id];
    const hasCount = stats.count !== null && stats.count !== undefined;
    const countTxt = hasCount ? String(stats.count) : '';
    let countSize = n.h >= 56 ? 30 : 27;
    if (ka()) countSize = n.w < 190 ? 16 : n.w < 280 ? 22 : (n.h >= 64 ? 28 : 22);
    const lo = Object.assign({}, labelOpts());
    if (ka() && n.w < 220) lo.trackingEm = 0.04;
    else if (ka() && n.w < 320) lo.trackingEm = 0.06;
    const ro = rateOpts();
    const countW = hasCount ? textWidth(countTxt, countSize, 700, ro) : 0;
    const padX = n.w < 180 ? 10 : 14;
    const gapTC = 12; // gap between text block and count
    const mode = n.align || 'left'; // left | center (label centred in the box, count at right) | group (label+count centred together) | split
    let labelSize = ka() ? 12.5 : 15.5, subSize = ka() ? 10.5 : 12;
    const textW = (ls, ss) => Math.max(...lines.map((l, i) => textWidth(l, i === 0 ? ls : ss, 500, lo)));
    let avail;
    if (!hasCount) avail = n.w - padX * 2;
    else if (mode === 'center') avail = n.w - 2 * (padX + countW + gapTC); // symmetric reservation keeps the label centred
    else avail = n.w - padX * 2 - countW - gapTC;
    let guard = 0;
    const minLabel = ka() ? 8 : 10.5;
    while (textW(labelSize, subSize) > avail && labelSize > minLabel && guard++ < 24) { labelSize -= 0.5; subSize = Math.max(ka() ? 7.5 : 9.5, subSize - 0.35); }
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
      styleLabel(t, ln);
      if (!ka() && i === 0) t.setAttribute('font-weight', '650');
      top += size + gapLS;
    });
    if (hasCount) {
      let cx = n.x + n.w - padX;
      if (mode === 'group') cx = tx + tw + gapTC + 8 + countW;
      const c = svgEl('text', { x: cx, y: cy + 1, 'font-size': countSize, class: 'count', fill: st.fg, 'text-anchor': 'end', 'dominant-baseline': 'middle' }, g);
      styleMark(c);
      c.textContent = countTxt;
    }
    if (stats.kind === 'stage' && stats.stuck > 0) {
      const r = ka() ? 11 : 9.5; const bx = n.x + n.w - 1, by = n.y + 1;
      const bg = svgEl('g', { class: 'stuck-badge' }, g);
      const onLightFill = ka() && /^#(F2EFE9|E85A1A)$/i.test(st.bg);
      if (ka()) svgEl('circle', { cx: bx, cy: by, r, fill: '#C1272D', stroke: onLightFill ? '#1F1F1F' : '#F2EFE9', 'stroke-width': 1.5 }, bg);
      else svgEl('circle', { cx: bx, cy: by, r, fill: '#FFFFFF', stroke: '#B91C1C', 'stroke-width': 1.6 }, bg);
      const t = svgEl('text', { x: bx, y: by + 0.5, 'font-size': 11, 'font-weight': 750, fill: ka() ? '#F2EFE9' : '#B91C1C', 'text-anchor': 'middle', 'dominant-baseline': 'middle' }, bg);
      if (ka()) t.setAttribute('font-family', '"IBM Plex Mono", ui-monospace, monospace');
      t.textContent = String(stats.stuck);
      const days = stageCfg(n.metric.stage).stuck_after_days;
      svgEl('title', {}, bg).textContent = ka()
        ? `${stats.stuck} stuck. Over ${days} days in this stage.`
        : `${stats.stuck} stuck (over ${days} days in stage)`;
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
    const themed = themeOwnsLook() && themePack && themePack.chart && themePack.chart.legend;
    const items = themed && themed.length ? themed : (L.legend || []);
    if (!items.length) return;
    let [x, y] = L.legend_at || [40, L.canvas.height - 22];
    const ink = ka() ? 'var(--ka-ink)' : '#44403C';
    const lo = labelOpts();
    for (const it of items) {
      const st = (it.mark && markStyle(it.mark)) || roleStyle(it.role);
      svgEl('rect', { x, y: y - 11, width: 18, height: 13, rx: ka() ? 2 : 3, fill: st.bg, stroke: st.border || st.bg, 'stroke-width': st.stroke || 1, 'stroke-dasharray': st.dash || null }, parent);
      const t = svgEl('text', { x: x + 26, y, class: 'legend-text', 'font-size': 13, fill: ink, 'dominant-baseline': 'middle' }, parent);
      styleLabel(t, it.label);
      x += 26 + textWidth(it.label, 13, 500, lo) + 26;
    }
    const solid = ka() ? 'Solid is the happy path.' : 'Solid = happy path';
    const dotted = ka() ? 'Dotted is loss or churn.' : 'Dotted = loss / churn';
    svgEl('line', { x1: x, y1: y, x2: x + 30, y2: y, stroke: arrowColor('happy'), 'stroke-width': 2.4 }, parent);
    const t1 = svgEl('text', { x: x + 38, y, class: 'legend-text', 'font-size': 13, fill: ink, 'dominant-baseline': 'middle' }, parent);
    styleLabel(t1, solid);
    const x2 = x + 38 + textWidth(solid, 13, 500, lo) + 24;
    svgEl('line', { x1: x2, y1: y, x2: x2 + 30, y2: y, stroke: arrowColor('loss'), 'stroke-width': 2.4, 'stroke-dasharray': '2 6', 'stroke-linecap': 'round' }, parent);
    const t2 = svgEl('text', { x: x2 + 38, y, class: 'legend-text', 'font-size': 13, fill: ink, 'dominant-baseline': 'middle' }, parent);
    styleLabel(t2, dotted);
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
  function nodeName(n) { return (n.lines || []).join(' ').replace(/\s+/g, ' '); }
  function nodeAria(n, s) {
    if (s.kind === 'stage') return `${nodeName(n)}: ${s.count} deals. Press Enter for the list.`;
    return `${nodeName(n)}: ${s.count}. Press Enter for the list.`;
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
        ['Avg days in stage', s.avg_days === null ? blank() : num(s.avg_days, 1)],
        ['Stuck' + (sc && sc.stuck_after_days ? ` (> ${sc.stuck_after_days} d)` : ''), s.stuck ? num(s.stuck) : '0'],
        [(ka() ? 'Entered, ' : 'Entered · ') + pl, num(s.entered)],
        [(ka() ? 'Left, ' : 'Left · ') + pl, num(s.left)],
      ]);
    } else if (s.kind === 'attribute') {
      body = rows([
        ['Deals', num(s.count)],
        ['Value', money(s.value, cur, true)],
      ]);
    } else if (s.kind === 'transitions') {
      body = rows([
        [(ka() ? 'Deals, ' : 'Deals · ') + pl, num(s.count)],
        ['Value', money(s.value, cur, true)],
      ]);
    }
    const note = (n.metric && n.metric.note) || '';
    const stageSub = ka() ? 'Deals in this stage now.' : 'Current stage snapshot';
    const foot = ka()
      ? `${note ? esc(note) + ' ' : ''}Open the list of deals.`
      : `${note ? esc(note) + ' · ' : ''}Click to list deals`;
    tip(`<h3>${esc(nodeName(n))}</h3>${s.kind === 'stage' ? `<p class="tt-sub">${stageSub}</p>` : ''}<dl>${body}</dl><p class="tt-foot">${foot}</p>`, g);
  }
  function showEdgeTip(e, s, g) {
    const cur = cfg().currency || 'USD'; const pl = periodLabel().toLowerCase();
    const m = e.metric || {};
    let title = e.label || 'Transition';
    let sub = '';
    if (m.type === 'transition') sub = ka() ? `${m.from_stage} to ${m.to_stage}` : `${m.from_stage} → ${m.to_stage}`;
    else if (m.type === 'transitions') sub = m.transitions.map(([f, t]) => ka() ? `${f} to ${t}` : `${f} → ${t}`).join(ka() ? '. ' : ' · ');
    let body;
    if (s && m.type !== 'none') {
      body = rows([
        [(ka() ? 'Conversion, ' : 'Conversion · ') + pl, pct(s.rate), ka() ? '' : 'accent'],
        [(ka() ? 'Moved, ' : 'Moved · ') + pl, `${num(s.moved)} of ${num(s.exits)} exits`],
        ['Value moved', money(s.value, cur, true)],
      ]);
    } else body = '';
    const note = m.note || '';
    const foot = note ? esc(note) : (ka() ? 'Open the deals that made this move.' : 'Click to list the deals that made this move');
    tip(`<h3>${esc(title)}</h3>${sub ? `<p class="tt-sub">${esc(sub)}</p>` : ''}${body ? `<dl>${body}</dl>` : ''}<p class="tt-foot">${foot}</p>`, g);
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
  function openNode(n) { state.selection = { kind: 'node', id: n.id }; state.query = ''; state.sort = { key: null, dir: 'desc' }; openDrawer(); }
  function openEdge(e) { state.selection = { kind: 'edge', id: e.id }; state.query = ''; state.sort = { key: 'date', dir: 'desc' }; openDrawer(); }

  function openDrawer() {
    hideTip();
    state.lastFocus = document.activeElement;
    $('drawer').hidden = false; $('scrim').hidden = false;
    renderDrawer(); markSelection();
    setTimeout(() => $('drawer-search').focus(), 30);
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
    if (sel.kind === 'node') {
      const n = findNode(sel.id); const s = nodeStats(n);
      title = nodeName(n);
      if (s.kind === 'stage') {
        eyebrow = 'Stage';
        sub = ka() ? 'Deals in this stage now.' : 'Deals currently in this stage';
        const sc = stageCfg(s.stage);
        statsHtml = statBlocks([['Deals', num(s.count)], ['Value', money(s.value, cur, true)], ['Avg days', s.avg_days === null ? blank() : num(s.avg_days, 1)], ['Stuck', num(s.stuck) + (sc && sc.stuck_after_days ? ` <small>&gt;${sc.stuck_after_days}d</small>` : '')]]);
        columns = dealColumns();
        rowsData = s.deals.map((d) => dealRow(d));
      } else {
        eyebrow = s.kind === 'transitions' ? (ka() ? 'Operating loop. ' + pl : 'Operating loop · ' + pl) : 'Group';
        sub = (n.metric && n.metric.note) || '';
        statsHtml = statBlocks([['Deals', num(s.count)], ['Value', money(s.value, cur, true)]]);
        columns = dealColumns();
        rowsData = s.deals.map((d) => dealRow(d));
      }
    } else {
      const e = findEdge(sel.id); const s = edgeStats(e); const m = e.metric || {};
      eyebrow = ka() ? 'Transition. ' + pl : 'Transition · ' + pl;
      title = e.label || 'Transition';
      sub = m.type === 'transition' ? (ka() ? `${m.from_stage} to ${m.to_stage}` : `${m.from_stage} → ${m.to_stage}`) : m.type === 'transitions' ? m.transitions.map(([f, t]) => ka() ? `${f} to ${t}` : `${f} → ${t}`).join(ka() ? '. ' : ' · ') : '';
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
  }
  function statBlocks(items) {
    return items.map(([k, v]) => `<div class="stat"><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join('');
  }

  function dealColumns() {
    return [
      { key: 'name', label: 'Deal', type: 'text', w: '30%' },
      { key: 'owner', label: 'Owner', type: 'text', w: '14%' },
      { key: 'value', label: 'Value', type: 'num', cls: 'num', w: '13%' },
      { key: 'days', label: 'Days in stage', short: 'Days', type: 'num', cls: 'num', w: '13%' },
      { key: 'next_step', label: 'Next step', type: 'text', w: '23%' },
      { key: 'crm', label: '', type: 'none', w: '7%' },
    ];
  }
  function transitionColumns() {
    return [
      { key: 'name', label: 'Deal', type: 'text', w: '30%' },
      { key: 'owner', label: 'Owner', type: 'text', w: '14%' },
      { key: 'value', label: 'Value', type: 'num', cls: 'num', w: '13%' },
      { key: 'date', label: 'Moved on', type: 'date', w: '17%' },
      { key: 'to', label: 'Now in', type: 'text', w: '19%' },
      { key: 'crm', label: '', type: 'none', w: '7%' },
    ];
  }
  function dealRow(d) {
    const days = dealDays(d);
    return {
      name: d.name, owner: d.owner || blank(), value: d.value, days: days === null ? null : Math.round(days),
      next_step: d.next_step || '', next_step_date: d.next_step_date, stuck: isStuck(d), crm_url: d.crm_url, stage: d.stage,
    };
  }
  function transitionRow(c, d) {
    return {
      name: (d && d.name) || c.deal_name || c.deal_id, owner: (d && d.owner) || blank(), value: d ? d.value : null,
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
    tbody.innerHTML = rowsF.length ? rowsF.map((r) => '<tr>' + columns.map((c) => {
      switch (c.key) {
        case 'name': return `<td class="name">${esc(r.name)}${r.stuck ? '<span class="stuck">stuck</span>' : ''}</td>`;
        case 'owner': return `<td>${esc(r.owner)}</td>`;
        case 'value': return `<td class="num">${r.value ? esc(money(r.value, cur, false)) : `<span class="muted">${esc(blank())}</span>`}</td>`;
        case 'days': return `<td class="num">${r.days === null || r.days === undefined ? esc(blank()) : r.days}</td>`;
        case 'next_step': return `<td>${r.next_step ? esc(r.next_step) : `<span class="muted">${esc(blank())}</span>`}${r.next_step_date ? `<div class="muted" style="font-size:${ka() ? '16px' : '11.5px'}">${esc(fmtDate(r.next_step_date, tz()))}</div>` : ''}</td>`;
        case 'date': return `<td>${esc(fmtDate(r.date, tz()))}</td>`;
        case 'to': return `<td>${esc(r.to || blank())}</td>`;
        case 'crm': return `<td class="num">${r.crm_url ? `<a class="crm" href="${esc(r.crm_url)}" target="_blank" rel="noopener noreferrer">${esc(crmLabel)} ↗</a>` : ''}</td>`;
        default: return '<td></td>';
      }
    }).join('') + '</tr>').join('') : `<tr><td colspan="${columns.length}" class="empty">No deals match.</td></tr>`;
    $('drawer-count').textContent = rowsF.length === data.length ? `${data.length} deal${data.length === 1 ? '' : 's'}` : `${rowsF.length} of ${data.length}`;
    const search = $('drawer-search');
    if (search.value !== state.query) search.value = state.query;
  }

  // ---------------------------------------------------------------- footer
  function fmtMs(ms) {
    const parts = new Intl.DateTimeFormat('en-GB', { timeZone: tz(), day: 'numeric', month: 'short', year: 'numeric' }).formatToParts(new Date(ms));
    const g = {};
    for (const p of parts) if (p.type !== 'literal') g[p.type] = p.value;
    return g.day + ' ' + g.month + ' ' + g.year;
  }
  function renderSpec() {
    const plate = $('spec-plate');
    if (!plate) return;
    if (!ka()) { plate.hidden = true; return; }
    plate.hidden = false;
    const deals = state.payload.deals || [];
    const changes = state.payload.stage_changes || [];
    const times = [];
    for (const d of deals) { const t = parseT(d.created_at); if (!isNaN(t)) times.push(t); }
    for (const c of changes) { const t = parseT(c.occurred_at); if (!isNaN(t)) times.push(t); }
    const span = times.length ? fmtMs(Math.min.apply(null, times)) + ' to ' + fmtMs(Math.max.apply(null, times)) : blank();
    const stages = (state.payload.stages_config || []).length || ((cfg().headline && cfg().headline.pipeline_stages) || []).length;
    const facts = [
      ['Span', span],
      ['Deals on file', num(deals.length)],
      ['Stages tracked', num(stages)],
      ['Data as of', fmtDate(state.payload.generated_at, tz())],
    ];
    $('spec-facts').innerHTML = facts.map(([k, v]) => `<div class="spec-row"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');
  }
  function renderFooter() {
    const p = state.payload;
    const when = fmtDateTime(p.generated_at, tz());
    if (ka()) {
      const src = p.sample ? 'Sample data.' : (p.source === 'static' ? 'Static file.' : 'Live data.');
      let extra = '';
      if (p.unmapped_stages && p.unmapped_stages.length) {
        const n = p.unmapped_stages.reduce((s, u) => s + u.count, 0);
        extra += ' ' + n + ' deals sit outside this process.';
      }
      if (p.stale) extra += ' Live refresh failed. Showing the last good data.';
      $('foot').innerHTML = `<span>Stage counts show the deals in that stage now. Arrow rates use moves in the selected period.</span><span>Updated ${esc(when)}. ${esc(src)}${esc(extra)}</span>`;
      return;
    }
    const src = p.source === 'static' ? 'static file' : p.source === 'sample' ? 'sample data' : 'n8n · Attio + event log';
    const unmapped = p.unmapped_stages && p.unmapped_stages.length ? ` · ${p.unmapped_stages.reduce((s, u) => s + u.count, 0)} deals in stages outside the process (${p.unmapped_stages.map((u) => u.stage).join(', ')})` : '';
    const stale = p.stale ? ` · STALE: ${p.stale_reason || 'live refresh failed'}, showing the last good data` : '';
    $('foot').innerHTML = `<span>Conversion on an arrow = deals that made that move ÷ deals that left the source stage, in the selected period. Stage counts are current.</span><span>Updated ${esc(when)} · ${esc(src)}${esc(unmapped)}${esc(stale)}</span>`;
  }

  // ---------------------------------------------------------------- init
  function showState(msg) { const s = $('state'); s.textContent = msg; s.classList.add('show'); }
  function hideState() { $('state').classList.remove('show'); }

  async function init() {
    showState('Loading dashboard…');
    try {
      state.payload = await loadPayload();
    } catch (e) { showState(e.message); return; }
    const periods = cfg().periods || [{ id: '30d' }, { id: '90d' }, { id: 'ytd' }];
    const qp = new URLSearchParams(location.search).get('period');
    state.period = periods.some((p) => p.id === qp) ? qp : (cfg().default_period || periods[0].id);
    try { await applyTheme(); } catch (e) { showState(e.message); return; }
    hideState();
    renderPeriods(); renderKpis(); renderSpec(); renderChart(); renderFooter();

    $('drawer-close').addEventListener('click', closeDrawer);
    $('scrim').addEventListener('click', closeDrawer);
    $('drawer-search').addEventListener('input', (e) => { state.query = e.target.value; renderDrawer(); });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { if (!$('drawer').hidden) closeDrawer(); hideTip(); }
      if (e.key === 'Tab' && !$('drawer').hidden) {
        const f = $('drawer').querySelectorAll('button, input, a[href]');
        const first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
    window.addEventListener('resize', () => { fitChart(); hideTip(); });
    $('chart-scroll').addEventListener('scroll', hideTip);
    window.ssDashboard = { state, setPeriod, openNode: (id) => openNode(findNode(id)), openEdge: (id) => openEdge(findEdge(id)), headline, nodeStats, edgeStats };
  }
  init();
})();
