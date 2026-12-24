/* Dashboard ops helpers: template overrides, node settings, ownership, funnel flags.
 * Loaded before app.js. User-authored strings stay text; this file does not touch HTML. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.ssOps = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const LOW_CONVERSION = 0.30;
  const STUCK_SHARE = 0.35;

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function defaultSettings(node) {
    const raw = (node && node.settings) || {};
    const kind = raw.kind || ((node && node.messages && node.messages.length) ? 'messaging' : 'human');
    const out = {
      kind: kind,
      handling: raw.handling === 'automated' ? 'automated' : 'manual',
      live_dialing: false,
    };
    if (raw.test_share_pct != null) out.test_share_pct = Number(raw.test_share_pct);
    else if (kind === 'ai_voice') out.test_share_pct = 20;
    return out;
  }

  function mergeSettings(node, overrides) {
    const base = defaultSettings(node);
    const hit = (overrides || []).find((row) => row && row.node_id === node.id);
    if (!hit) return base;
    return {
      kind: base.kind,
      handling: hit.handling === 'automated' ? 'automated' : 'manual',
      live_dialing: false,
      test_share_pct: hit.test_share_pct == null ? base.test_share_pct : Number(hit.test_share_pct),
    };
  }

  function mergeMessages(node, overrides) {
    const defaults = (node && Array.isArray(node.messages) ? node.messages : []).map((m) => {
      const copy = Object.assign({}, m);
      if (copy.active === undefined) copy.active = true;
      copy.overridden = false;
      return copy;
    });
    const byId = {};
    defaults.forEach((m) => { byId[m.id] = m; });
    (overrides || []).forEach((row) => {
      if (!row || row.node_id !== node.id) return;
      const id = row.template_id || row.id;
      const prev = byId[id] || { id: id };
      byId[id] = Object.assign({}, prev, {
        id: id,
        label: row.label != null ? row.label : prev.label,
        channel: row.channel || prev.channel,
        trigger: row.trigger != null ? row.trigger : prev.trigger,
        touchpoint: row.touchpoint != null ? row.touchpoint : prev.touchpoint,
        day_offset: row.day_offset != null ? row.day_offset : prev.day_offset,
        subject: row.subject != null ? row.subject : prev.subject,
        body: row.body != null ? row.body : prev.body,
        notes: row.notes != null ? row.notes : prev.notes,
        active: row.active !== false,
        overridden: true,
        sample_values: prev.sample_values,
      });
    });
    return Object.keys(byId).map((k) => byId[k]);
  }

  function applyLayout(layout, ops) {
    const next = clone(layout || { nodes: [], edges: [] });
    const templates = (ops && ops.templates) || [];
    const settings = (ops && ops.node_settings) || [];
    (next.nodes || []).forEach((node) => {
      node.messages = mergeMessages(node, templates);
      if (!node.messages.length) delete node.messages;
      node.settings = mergeSettings(node, settings);
    });
    return next;
  }

  function ownershipMap(ops) {
    const map = {};
    ((ops && ops.ownership) || []).forEach((row) => {
      if (row && row.deal_id) map[row.deal_id] = row;
    });
    return map;
  }

  function personById(ops, id) {
    return ((ops && ops.people) || []).find((p) => p.id === id) || null;
  }

  function ownerLabel(deal, ops) {
    const row = ownershipMap(ops)[deal.id];
    if (row && row.owner_user_id) {
      const person = personById(ops, row.owner_user_id);
      return (person && (person.name || person.email)) || row.owner_email || 'Assigned';
    }
    if (row && !row.owner_user_id) return 'Unassigned';
    return deal.owner || 'Unassigned';
  }

  function isUnassigned(deal, ops) {
    const row = ownershipMap(ops)[deal.id];
    if (row) return !row.owner_user_id;
    return !deal.owner;
  }

  function isMine(deal, ops) {
    const viewer = ops && ops.viewer;
    if (!viewer) return false;
    const row = ownershipMap(ops)[deal.id];
    if (row) return row.owner_user_id === viewer.id;
    const label = String(deal.owner || '').toLowerCase();
    return label && (label === String(viewer.name || '').toLowerCase() || label === String(viewer.email || '').toLowerCase());
  }

  function happyPathEdges(layout) {
    return ((layout && layout.edges) || []).filter((e) => {
      const m = e.metric || {};
      return e.type === 'happy' && (m.type === 'transition' || m.type === 'transitions');
    });
  }

  function funnelFlags(layout, edgeStatsFn, stageStatsFn) {
    const flags = [];
    happyPathEdges(layout).forEach((edge) => {
      const stats = edgeStatsFn(edge);
      if (!stats || stats.rate == null) return;
      const low = stats.exits >= 4 && stats.rate < LOW_CONVERSION;
      const fromStage = (edge.metric && edge.metric.from_stage) || '';
      const stage = fromStage ? stageStatsFn(fromStage) : null;
      const stuckShare = stage && stage.count ? stage.stuck / stage.count : 0;
      const stalled = stage && stage.stuck >= 3 && stuckShare >= STUCK_SHARE;
      if (low || stalled) {
        flags.push({
          edge_id: edge.id,
          from_stage: fromStage,
          to_stage: (edge.metric && edge.metric.to_stage) || '',
          label: Array.isArray(edge.label) ? edge.label.join(' ') : (edge.label || edge.id),
          rate: stats.rate,
          moved: stats.moved,
          exits: stats.exits,
          stuck: stage ? stage.stuck : 0,
          low: low,
          stalled: !!stalled,
        });
      }
    });
    return flags;
  }

  function emptyOps() {
    return {
      preview: true,
      can_edit: true,
      viewer: { id: 'preview-alex', email: 'alex@example.com', name: 'Alex', role: 'owner' },
      people: [],
      templates: [],
      node_settings: [],
      ownership: [],
    };
  }

  return {
    LOW_CONVERSION: LOW_CONVERSION,
    defaultSettings: defaultSettings,
    mergeSettings: mergeSettings,
    mergeMessages: mergeMessages,
    applyLayout: applyLayout,
    ownershipMap: ownershipMap,
    personById: personById,
    ownerLabel: ownerLabel,
    isUnassigned: isUnassigned,
    isMine: isMine,
    happyPathEdges: happyPathEdges,
    funnelFlags: funnelFlags,
    emptyOps: emptyOps,
  };
});
