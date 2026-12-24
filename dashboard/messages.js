/* Per-node message templates for the KPI dashboard.
 * Loaded before app.js (no build step). Also require()-able from Node tests.
 * User-authored strings are never parsed as HTML: the drawer mounts tokens with
 * text nodes, and bodyToHtml escapes every character outside a fixed tag allowlist. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.ssMessages = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const CHANNELS = ['email', 'linkedin', 'sms', 'calendar', 'call', 'slack', 'voice'];
  const CHANNEL_LABEL = {
    email: 'Email',
    linkedin: 'LinkedIn',
    sms: 'SMS',
    calendar: 'Calendar',
    call: 'Call',
    slack: 'Slack',
    voice: 'AI voice',
  };
  // Used when a template has {{variables}} but no sample_values entry for that name.
  const DEFAULT_SAMPLES = {
    first_name: 'Jordan',
    last_name: 'Lee',
    company: 'Acme',
    sender_name: 'Alex',
    booking_link: 'https://example.com/book',
    problem: 'manual handoffs between quoting and production',
    role: 'operations lead',
  };
  const VAR_RE = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g;

  function escapeHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function nodeMessages(node) {
    const list = node && Array.isArray(node.messages) ? node.messages : [];
    return list.filter((m) => m && typeof m === 'object' && (m.body || m.label));
  }

  function sequenceMessages(node) {
    return nodeMessages(node).slice().sort((a, b) => {
      const ta = a.touchpoint == null ? 99 : Number(a.touchpoint);
      const tb = b.touchpoint == null ? 99 : Number(b.touchpoint);
      if (ta !== tb) return ta - tb;
      return String(a.label || a.id).localeCompare(String(b.label || b.id));
    });
  }

  function sampleMap(message) {
    const out = Object.assign({}, DEFAULT_SAMPLES);
    const extra = message && message.sample_values;
    if (extra && typeof extra === 'object') {
      for (const [k, v] of Object.entries(extra)) {
        if (typeof v === 'string' || (typeof v === 'number' && !Number.isNaN(v))) out[k] = String(v);
      }
    }
    return out;
  }

  function hasPlaceholders(text) {
    return new RegExp(VAR_RE.source).test(String(text || ''));
  }

  function canPreview(message) {
    if (!message) return false;
    return hasPlaceholders(message.subject) || hasPlaceholders(message.body);
  }

  function tokenize(text, samples, mode) {
    const src = String(text ?? '');
    const map = samples || {};
    const out = [];
    const re = new RegExp(VAR_RE.source, 'g');
    let last = 0;
    let m;
    while ((m = re.exec(src))) {
      if (m.index > last) out.push({ type: 'text', text: src.slice(last, m.index) });
      const name = m[1];
      const known = Object.prototype.hasOwnProperty.call(map, name);
      const raw = known ? String(map[name]) : '';
      const filled = mode === 'example' && known && raw !== '';
      out.push({ type: 'var', name: name, value: filled ? raw : null });
      last = m.index + m[0].length;
    }
    if (last < src.length) out.push({ type: 'text', text: src.slice(last) });
    return out;
  }

  function tokensToHtml(tokens) {
    return tokens.map((t) => {
      if (t.type === 'text') return escapeHtml(t.text).replace(/\n/g, '<br>');
      if (t.value !== null) return '<span class="var-chip is-sample">' + escapeHtml(t.value) + '</span>';
      return '<span class="var-chip">' + escapeHtml('{{' + t.name + '}}') + '</span>';
    }).join('');
  }

  function bodyToHtml(text, samples, mode) {
    const paras = String(text ?? '').split(/\n{2,}/);
    return paras.map((p) => '<p>' + tokensToHtml(tokenize(p, samples || {}, mode)) + '</p>').join('');
  }

  function plainFromTokens(tokens) {
    return tokens.map((t) => (t.type === 'text' ? t.text : (t.value !== null ? t.value : '{{' + t.name + '}}'))).join('');
  }

  function plainText(text, samples, mode) {
    return plainFromTokens(tokenize(text, samples, mode));
  }

  function copyPayload(message, mode) {
    const samples = sampleMap(message);
    const use = mode === 'example' ? 'example' : 'template';
    const subject = message && message.subject ? plainText(message.subject, samples, use) : '';
    const body = plainText((message && message.body) || '', samples, use);
    return subject ? subject + '\n\n' + body : body;
  }

  function mountInline(parent, text, samples, mode) {
    const doc = parent.ownerDocument || document;
    for (const t of tokenize(text, samples, mode)) {
      if (t.type === 'text') {
        const parts = t.text.split('\n');
        parts.forEach((part, i) => {
          if (i) parent.appendChild(doc.createElement('br'));
          if (part) parent.appendChild(doc.createTextNode(part));
        });
      } else {
        const span = doc.createElement('span');
        span.className = 'var-chip' + (t.value !== null ? ' is-sample' : '');
        span.textContent = t.value !== null ? t.value : ('{{' + t.name + '}}');
        parent.appendChild(span);
      }
    }
  }

  function mountBody(container, text, samples, mode) {
    const doc = container.ownerDocument || document;
    container.replaceChildren();
    for (const para of String(text ?? '').split(/\n{2,}/)) {
      const p = doc.createElement('p');
      mountInline(p, para, samples, mode);
      container.appendChild(p);
    }
  }

  return {
    CHANNELS: CHANNELS,
    CHANNEL_LABEL: CHANNEL_LABEL,
    DEFAULT_SAMPLES: DEFAULT_SAMPLES,
    escapeHtml: escapeHtml,
    nodeMessages: nodeMessages,
    sequenceMessages: sequenceMessages,
    sampleMap: sampleMap,
    hasPlaceholders: hasPlaceholders,
    canPreview: canPreview,
    tokenize: tokenize,
    tokensToHtml: tokensToHtml,
    bodyToHtml: bodyToHtml,
    plainText: plainText,
    copyPayload: copyPayload,
    mountInline: mountInline,
    mountBody: mountBody,
  };
});
