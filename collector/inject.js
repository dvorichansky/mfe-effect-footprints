//# sourceURL=__mfc__.js
/*
 * Effect-footprint collector: page-side instrumentation (Playwright init script).
 *
 * Records accesses to four shared resources of the model (Table 1.1 of the report):
 *   G  global namespace   location = own property of window that is absent in the empty document
 *   S  storage            location = "local:<key>" | "session:<key>"
 *   D  document tree      location = value of the id attribute (document scope only, not shadow trees)
 *   C  style cascade      location = "sel:<selector>" (rule with at least one ordinary declaration)
 *                                    | "var:<--custom-property>"; reads are not observable
 *   C2 (sensitivity)      location = "<selector>|<property>"
 *
 * Every access is attributed to the script at the top of the call stack (first frame that is not
 * this file); the first 12 frame URLs are kept for alternative attribution rules.
 *
 * Config (window.__MFC_CONFIG, set by a preceding init script):
 *   trapNames: names of globals seen in the discovery run; accessor traps are installed for them
 *              before any page script runs, so that their creation is attributed by stack.
 *
 * A write that does not change the value (Object.is / same string) is recorded as a read.
 */
(() => {
  'use strict';
  if (window.__mfc_collect) return;
  const CFG = window.__MFC_CONFIG || {};
  const W = window;
  const O = Object;
  const defineProperty = O.defineProperty;
  const getOwnPropertyDescriptor = O.getOwnPropertyDescriptor;
  const getOwnPropertyNames = O.getOwnPropertyNames;
  const NativeError = Error;
  const now = () => Math.round(performance.now());
  const MAX_EVENTS = 300000;
  const OWN = (k) => typeof k === 'string' && (k.startsWith('__mfc') || k.startsWith('__MFC'));

  // ---------------------------------------------------------------- stack and recording
  const FRAME_URL = /((?:https?|file|chrome-extension):\/\/[^\s()]+?):\d+:\d+/;
  function stackUrls() {
    const lim = NativeError.stackTraceLimit;
    NativeError.stackTraceLimit = 40;
    const s = new NativeError().stack || '';
    NativeError.stackTraceLimit = lim;
    const out = [];
    const lines = s.split('\n');
    for (let i = 1; i < lines.length; i++) {
      const ln = lines[i];
      if (ln.indexOf('__mfc__') !== -1) continue;
      const m = FRAME_URL.exec(ln);
      const u = m ? m[1] : (ln.indexOf('<anonymous>') !== -1 ? '<anonymous>' : '');
      if (!u) continue;
      if (out.length && out[out.length - 1] === u) continue;
      out.push(u);
      if (out.length >= 12) break;
    }
    return out;
  }

  const events = [];
  const seen = new Map();
  let dropped = 0;
  function recWith(r, l, a, urls, method) {
    const top = urls[0] || '';
    const key = r + '\u0001' + l + '\u0001' + a + '\u0001' + top;
    const e = seen.get(key);
    if (e) { e.n++; return; }
    if (events.length >= MAX_EVENTS) { dropped++; return; }
    const ev = { r, l, a, s: top, st: urls, n: 1, t: now(), m: method };
    seen.set(key, ev);
    events.push(ev);
  }
  // Hot reads of the same location by the same caller are cheap after the first one only if we
  // skip the stack walk; a per-location counter caps the cost on pathological pages.
  const hot = new Map();
  let quiet = false;   // set while the collector itself reads globals
  function rec(r, l, a) {
    if (quiet) return;
    const k = r + '\u0001' + l + '\u0001' + a;
    const c = (hot.get(k) || 0) + 1;
    hot.set(k, c);
    if (c > 3000) { dropped++; return; }
    recWith(r, l, a, stackUrls(), 'stack');
  }
  function stackInfo() { return stackUrls(); }

  // ---------------------------------------------------------------- G: global namespace
  const baseline = new Set(getOwnPropertyNames(W));
  const known = new Set(baseline);
  const creator = new Map();          // name -> script URL that created it (for MF container detection)
  const trapped = new Set();

  function installTrap(name, hasValue, value) {
    let val = value;
    let exists = hasValue;
    try {
      defineProperty(W, name, {
        configurable: true,
        enumerable: true,
        get() { rec('G', name, 'R'); return val; },
        set(v) {
          if (exists && O.is(v, val)) {
            rec('G', name, 'R');
          } else {
            rec('G', name, 'W');
            if (!exists && !creator.has(name)) creator.set(name, stackUrls()[0] || '');
          }
          val = v;
          exists = true;
        },
      });
      trapped.add(name);
      return true;
    } catch (e) {
      return false;
    }
  }

  for (const name of (CFG.trapNames || [])) {
    if (typeof name !== 'string' || OWN(name) || baseline.has(name)) continue;
    if (installTrap(name, false, undefined)) known.add(name);
  }

  // Finds globals created without passing through a trap (var/function declarations, names not seen
  // in the discovery run) and converts configurable data properties to traps.
  function diffGlobals(attribUrl, method) {
    let names;
    try { names = getOwnPropertyNames(W); } catch (e) { return; }
    for (const name of names) {
      if (known.has(name) || OWN(name)) continue;
      known.add(name);
      if (/^\d+$/.test(name)) continue;           // indexed frames
      recWith('G', name, 'W', attribUrl ? [attribUrl] : [], method);
      if (!creator.has(name)) creator.set(name, attribUrl || '');
      const d = getOwnPropertyDescriptor(W, name);
      if (d && d.configurable && 'value' in d) installTrap(name, true, d.value);
    }
    // a trapped name redefined as a data property (function declaration) — attribute and re-trap
    for (const name of trapped) {
      const d = getOwnPropertyDescriptor(W, name);
      if (d && 'value' in d) {
        trapped.delete(name);
        recWith('G', name, 'W', attribUrl ? [attribUrl] : [], method);
        if (!creator.has(name)) creator.set(name, attribUrl || '');
        if (d.configurable) installTrap(name, true, d.value);
      }
    }
  }

  // Script-level checkpoint: top-level declarations of a classic script exist by its load event,
  // and a capturing listener on document runs before the element's own onload handlers (element
  // load events do not propagate to window).
  document.addEventListener('load', (e) => {
    const t = e.target;
    if (t && t.tagName === 'SCRIPT') diffGlobals(t.src || '', 'diff-load');
  }, true);

  // ---------------------------------------------------------------- S: storage
  let LS = null, SS = null;
  try { LS = W.localStorage; } catch (e) { /* blocked */ }
  try { SS = W.sessionStorage; } catch (e) { /* blocked */ }
  const area = (st) => (st === LS ? 'local:' : st === SS ? 'session:' : null);
  const SP = Storage.prototype;
  const sGet = SP.getItem, sSet = SP.setItem, sRem = SP.removeItem, sClear = SP.clear, sKey = SP.key;
  SP.getItem = function (k) {
    const a = area(this);
    if (a) rec('S', a + String(k), 'R');
    return sGet.apply(this, arguments);
  };
  SP.setItem = function (k, v) {
    const a = area(this);
    if (a) {
      const old = sGet.call(this, k);
      rec('S', a + String(k), old === String(v) ? 'R' : 'W');
    }
    return sSet.apply(this, arguments);
  };
  SP.removeItem = function (k) {
    const a = area(this);
    if (a) rec('S', a + String(k), sGet.call(this, k) === null ? 'R' : 'W');
    return sRem.apply(this, arguments);
  };
  SP.clear = function () {
    const a = area(this);
    if (a) {
      const n = this.length;
      for (let i = 0; i < n; i++) rec('S', a + sKey.call(this, i), 'W');
    }
    return sClear.apply(this, arguments);
  };
  // property-style access: localStorage.foo / localStorage['foo'] = ...
  function storageProxy(st) {
    const a = area(st);
    return new Proxy(st, {
      get(t, k) {
        if (typeof k === 'string' && !(k in SP)) {
          rec('S', a + k, 'R');
          return sGet.call(t, k) === null ? undefined : sGet.call(t, k);
        }
        const v = Reflect.get(t, k, t);
        return typeof v === 'function' ? v.bind(t) : v;
      },
      set(t, k, v) {
        if (typeof k === 'string' && !(k in SP)) { SP.setItem.call(t, k, v); return true; }
        return Reflect.set(t, k, v, t);
      },
      deleteProperty(t, k) {
        if (typeof k === 'string') SP.removeItem.call(t, k);
        return true;
      },
    });
  }
  for (const [name, st] of [['localStorage', LS], ['sessionStorage', SS]]) {
    if (!st) continue;
    const d = getOwnPropertyDescriptor(W, name) || getOwnPropertyDescriptor(Window.prototype, name);
    if (!d || !d.configurable) continue;
    const px = storageProxy(st);
    try {
      defineProperty(W, name, { configurable: true, enumerable: true, get: () => px });
    } catch (e) { /* ignore */ }
  }

  // ---------------------------------------------------------------- D: document tree (id)
  const idSetBy = new WeakMap();        // element -> Map(id -> stack)
  const insertedBy = new WeakMap();     // node -> stack (script that inserted the node)
  const DOC = document;
  let domReady = false;
  DOC.addEventListener('DOMContentLoaded', () => { domReady = true; diffGlobals('', 'diff-dcl'); }, true);

  function noteIdSet(el, v) {
    let m = idSetBy.get(el);
    if (!m) { m = new Map(); idSetBy.set(el, m); }
    m.set(String(v), stackInfo());
  }
  const idDesc = getOwnPropertyDescriptor(Element.prototype, 'id');
  defineProperty(Element.prototype, 'id', {
    configurable: true, enumerable: idDesc.enumerable,
    get: idDesc.get,
    set(v) { noteIdSet(this, v); return idDesc.set.call(this, v); },
  });
  const EP = Element.prototype;
  const setAttr = EP.setAttribute, setAttrNS = EP.setAttributeNS, toggleAttr = EP.toggleAttribute;
  EP.setAttribute = function (n, v) {
    if (typeof n === 'string' && n.toLowerCase() === 'id') noteIdSet(this, v);
    return setAttr.apply(this, arguments);
  };
  EP.setAttributeNS = function (ns, n, v) {
    if (typeof n === 'string' && n.toLowerCase() === 'id') noteIdSet(this, v);
    return setAttrNS.apply(this, arguments);
  };

  const hasIdInside = (n) => !!n && n.nodeType === 1 && (n.hasAttribute('id') || (n.querySelector && n.querySelector('[id]') !== null));
  const isStyleish = (n) => !!n && n.nodeType === 1 && (n.tagName === 'STYLE' || n.tagName === 'LINK');
  const containsStyle = (n) => isStyleish(n) || (!!n && n.nodeType === 1 && n.querySelector && n.querySelector('style,link[rel~="stylesheet"]') !== null);
  const scriptInserted = new WeakSet();
  function markInserted(nodes) {
    let st = null;
    for (const n of nodes) {
      if (!n || typeof n !== 'object') continue;
      if (n.nodeType === 11) { markInserted(Array.from(n.childNodes)); continue; }
      if (n.nodeType === 1 && n.tagName === 'SCRIPT') scriptInserted.add(n);
      if (hasIdInside(n) || containsStyle(n)) {
        if (!st) st = stackInfo();
        if (!insertedBy.has(n)) insertedBy.set(n, st);
      }
    }
  }
  const NP = Node.prototype;
  for (const [proto, names] of [
    [NP, ['appendChild', 'insertBefore', 'replaceChild']],
    [EP, ['append', 'prepend', 'before', 'after', 'replaceWith', 'replaceChildren', 'insertAdjacentElement']],
    [DocumentFragment.prototype, ['append', 'prepend', 'replaceChildren']],
  ]) {
    for (const name of names) {
      const orig = proto[name];
      if (typeof orig !== 'function') continue;
      proto[name] = function () {
        const nodes = name === 'insertAdjacentElement' ? [arguments[1]] : Array.from(arguments);
        markInserted(nodes);
        return orig.apply(this, arguments);
      };
    }
  }
  // HTML-string sinks: mark the nodes they create
  function wrapHtmlSetter(proto, prop) {
    const d = getOwnPropertyDescriptor(proto, prop);
    if (!d || !d.set) return;
    defineProperty(proto, prop, {
      configurable: true, enumerable: d.enumerable, get: d.get,
      set(v) {
        const s = String(v);
        const interesting = /\bid\s*=|<style|<link/i.test(s);
        const parent = prop === 'outerHTML' ? this.parentNode : this;
        const before = interesting && parent ? new Set(parent.childNodes) : null;
        const r = d.set.call(this, v);
        if (before) {
          const st = stackInfo();
          for (const c of parent.childNodes) if (!before.has(c) && !insertedBy.has(c)) insertedBy.set(c, st);
        }
        return r;
      },
    });
  }
  wrapHtmlSetter(EP, 'innerHTML');
  wrapHtmlSetter(EP, 'outerHTML');
  wrapHtmlSetter(ShadowRoot.prototype, 'innerHTML');
  const iah = EP.insertAdjacentHTML;
  EP.insertAdjacentHTML = function (pos, html) {
    if (/\bid\s*=|<style|<link/i.test(String(html))) {
      const parent = /^(beforebegin|afterend)$/i.test(pos) ? this.parentNode : this;
      const before = parent ? new Set(parent.childNodes) : null;
      const r = iah.apply(this, arguments);
      if (before) {
        const st = stackInfo();
        for (const c of parent.childNodes) if (!before.has(c) && !insertedBy.has(c)) insertedBy.set(c, st);
      }
      return r;
    }
    return iah.apply(this, arguments);
  };

  // reads: global lookups through document
  const DP = Document.prototype;
  const gebi = DP.getElementById, dqs = DP.querySelector, dqsa = DP.querySelectorAll;
  const ID_IN_SEL = /#(-?[_a-zA-Z -￿][\w -￿-]*)/g;
  function selectorIds(sel) {
    const s = String(sel).replace(/\[[^\]]*\]/g, '').replace(/(["'])(?:\\.|(?!\1).)*\1/g, '');
    const out = [];
    let m;
    ID_IN_SEL.lastIndex = 0;
    while ((m = ID_IN_SEL.exec(s))) out.push(m[1]);
    return out;
  }
  DP.getElementById = function (id) {
    if (this === DOC) rec('D', String(id), 'R');
    return gebi.apply(this, arguments);
  };
  DP.querySelector = function (sel) {
    if (this === DOC) for (const id of selectorIds(sel)) rec('D', id, 'R');
    return dqs.apply(this, arguments);
  };
  DP.querySelectorAll = function (sel) {
    if (this === DOC) for (const id of selectorIds(sel)) rec('D', id, 'R');
    return dqsa.apply(this, arguments);
  };

  // writes: an id becomes a document-scope location when an element carrying it is in the document.
  // The MutationObserver sees exactly that (it does not descend into shadow trees).
  const idSeen = new WeakMap();   // element -> Set(id) already recorded
  function attributeIdWrite(el, id, root) {
    let s = idSeen.get(el);
    if (!s) { s = new Set(); idSeen.set(el, s); }
    if (s.has(id)) return;
    s.add(id);
    const m = idSetBy.get(el);
    if (m && m.has(id)) { recWith('D', id, 'W', m.get(id), 'stack-id'); return; }
    // look for the inserting script on the element and its ancestors up to the inserted root
    for (let n = el; n; n = n.parentNode) {
      const st = insertedBy.get(n);
      if (st) { recWith('D', id, 'W', st, 'stack-insert'); return; }
      if (n === root) break;
    }
    recWith('D', id, 'W', domReady ? [] : [location.href], domReady ? 'unattributed' : 'parser');
  }
  function scanAdded(root) {
    if (root.nodeType !== 1) return;
    if (root.hasAttribute('id')) attributeIdWrite(root, root.getAttribute('id'), root);
    const list = root.querySelectorAll('[id]');
    for (const el of list) attributeIdWrite(el, el.getAttribute('id'), root);
  }
  const mo = new MutationObserver((records) => {
    for (const r of records) {
      if (r.type === 'childList') {
        for (const n of r.addedNodes) scanAdded(n);
      } else if (r.type === 'attributes' && r.target.nodeType === 1) {
        const v = r.target.getAttribute('id');
        if (v !== null) attributeIdWrite(r.target, v, r.target);
      }
    }
  });
  mo.observe(DOC, { childList: true, subtree: true, attributes: true, attributeFilter: ['id'] });

  // ---------------------------------------------------------------- C: style cascade
  const styleTextBy = new WeakMap();   // <style> -> stack of the script that set its text
  const sheetBy = new WeakMap();       // constructable sheet -> stack
  const ruleBy = new WeakMap();        // CSSRule inserted through insertRule -> stack
  const tcDesc = getOwnPropertyDescriptor(NP, 'textContent');
  defineProperty(NP, 'textContent', {
    configurable: true, enumerable: tcDesc.enumerable, get: tcDesc.get,
    set(v) {
      if (this.nodeType === 1 && this.tagName === 'STYLE') styleTextBy.set(this, stackInfo());
      return tcDesc.set.call(this, v);
    },
  });
  const CSP = CSSStyleSheet.prototype;
  const insRule = CSP.insertRule, rSync = CSP.replaceSync, rAsync = CSP.replace;
  CSP.insertRule = function (rule, index) {
    const i = insRule.apply(this, arguments);
    try { ruleBy.set(this.cssRules[i], stackInfo()); } catch (e) { /* ignore */ }
    return i;
  };
  if (CSP.addRule) {
    const addRule = CSP.addRule;
    CSP.addRule = function () {
      const r = addRule.apply(this, arguments);
      try { ruleBy.set(this.cssRules[this.cssRules.length - 1], stackInfo()); } catch (e) { /* ignore */ }
      return r;
    };
  }
  CSP.replaceSync = function () { sheetBy.set(this, stackInfo()); return rSync.apply(this, arguments); };
  CSP.replace = function () { sheetBy.set(this, stackInfo()); return rAsync.apply(this, arguments); };

  function ruleLocations(rule, out) {
    if (rule instanceof CSSStyleRule) {
      const st = rule.style;
      let plain = false;
      const vars = [];
      const props = [];
      for (let i = 0; i < st.length; i++) {
        const p = st[i];
        if (p.startsWith('--')) vars.push(p); else { plain = true; props.push(p); }
      }
      const sels = splitSelectors(rule.selectorText);
      if (plain) for (const s of sels) out.push(['C', 'sel:' + s]);
      for (const v of vars) out.push(['C', 'var:' + v]);
      for (const s of sels) for (const p of props) out.push(['C2', s + '|' + p]);
      if (rule.cssRules) for (const r of rule.cssRules) ruleLocations(r, out);   // nesting
    } else if (rule.cssRules && !(rule instanceof CSSKeyframesRule)) {
      for (const r of rule.cssRules) ruleLocations(r, out);                     // @media, @supports, @layer...
    }
  }
  function splitSelectors(text) {
    const out = [];
    let depth = 0, cur = '', q = null;
    for (const ch of String(text)) {
      if (q) { cur += ch; if (ch === q) q = null; continue; }
      if (ch === '"' || ch === "'") { q = ch; cur += ch; continue; }
      if (ch === '(' || ch === '[') depth++;
      if (ch === ')' || ch === ']') depth--;
      if (ch === ',' && depth === 0) { out.push(cur); cur = ''; continue; }
      cur += ch;
    }
    out.push(cur);
    return out.map((s) => s.trim().replace(/\s+/g, ' ')).filter(Boolean);
  }
  function walkSheet(sheet, writer, method, crossOrigin) {
    let rules;
    try { rules = sheet.cssRules; } catch (e) { rules = null; }
    if (!rules) {
      if (sheet.href) crossOrigin.push({ href: sheet.href, writer, method });
      return;
    }
    for (const rule of rules) {
      if (rule instanceof CSSImportRule) {
        if (rule.styleSheet) walkSheet(rule.styleSheet, writer, method, crossOrigin);
        continue;
      }
      const own = ruleBy.get(rule);
      const out = [];
      ruleLocations(rule, out);
      for (const [r, l] of out) recWith(r, l, 'W', own || writer, own ? 'stack-insertRule' : method);
    }
  }
  function collectCss() {
    const crossOrigin = [];
    for (const sheet of DOC.styleSheets) {
      const node = sheet.ownerNode;
      let writer = null, method = 'parser';
      if (node) {
        for (let n = node; n && !writer; n = n.parentNode) {
          if (insertedBy.has(n)) { writer = insertedBy.get(n); method = 'stack-insert'; }
        }
        if (styleTextBy.has(node)) { writer = styleTextBy.get(node); method = 'stack-text'; }
      }
      if (!writer) writer = [location.href];
      walkSheet(sheet, writer, method, crossOrigin);
    }
    for (const sheet of (DOC.adoptedStyleSheets || [])) {
      walkSheet(sheet, sheetBy.get(sheet) || [], sheetBy.has(sheet) ? 'stack-adopted' : 'unattributed', crossOrigin);
    }
    return crossOrigin;
  }
  // used by the Python side for cross-origin stylesheets (text fetched from the network log)
  W.__mfc_parseCss = (text, writer, method) => {
    const sheet = new CSSStyleSheet();
    try { rSync.call(sheet, String(text).replace(/@import[^;]+;/g, '')); } catch (e) { return 0; }
    const out = [];
    for (const rule of sheet.cssRules) ruleLocations(rule, out);
    for (const [r, l] of out) recWith(r, l, 'W', writer, method);
    return out.length;
  };

  // ---------------------------------------------------------------- Module Federation evidence
  function mfEvidence() {
    quiet = true;
    try { return mfEvidenceInner(); } finally { quiet = false; }
  }
  function mfEvidenceInner() {
    const containers = [];
    for (const name of getOwnPropertyNames(W)) {
      if (baseline.has(name) || OWN(name)) continue;
      let v;
      try { v = W[name]; } catch (e) { continue; }   // getter of a trap records a read; harmless
      if (v && (typeof v === 'object' || typeof v === 'function')) {
        let ok = false;
        // webpack/MF containers expose exactly {get, init} (MF 2.0 may add a couple of keys);
        // a looser test also matches libraries such as GSAP plugins
        try {
          ok = typeof v.get === 'function' && typeof v.init === 'function' && typeof v !== 'function' &&
            O.keys(v).length <= 4;
        } catch (e) { /* ignore */ }
        if (ok) containers.push({ name, creator: creator.get(name) || '', nkeys: O.keys(v).length });
      }
    }
    const fed = [];
    try {
      const F = W.__FEDERATION__;
      if (F && Array.isArray(F.__INSTANCES__)) {
        for (const inst of F.__INSTANCES__) {
          const o = inst && inst.options ? inst.options : {};
          fed.push({
            name: inst && inst.name,
            remotes: (o.remotes || []).map((r) => ({ name: r.name || r.alias, entry: r.entry || '' })),
          });
        }
      }
    } catch (e) { /* ignore */ }
    // remotes actually loaded by the MF 2.0 runtime: "name:entryUrl" keys
    const loaded = new Set();
    try {
      const F = W.__FEDERATION__;
      if (F && F.moduleInfo) for (const k of O.keys(F.moduleInfo)) loaded.add(k);
      if (F && Array.isArray(F.__INSTANCES__)) {
        for (const inst of F.__INSTANCES__) {
          if (inst && inst.moduleCache && inst.moduleCache.forEach) {
            inst.moduleCache.forEach((m, k) => {
              const e = m && m.remoteInfo && m.remoteInfo.entry;
              loaded.add(e ? k + ':' + e : k);
            });
          }
        }
      }
      const G = W.__GLOBAL_LOADING_REMOTE_ENTRY__;
      if (G) for (const k of O.keys(G)) loaded.add(k);
    } catch (e) { /* ignore */ }
    // Native Federation (ESM + import maps): remote name -> base URL
    const nativeRemotes = [];
    try {
      const N = W.__NATIVE_FEDERATION__;
      const m = N && (N.baseUrlToRemoteNames || N.remoteNamesToRemote);
      if (m && m.forEach) m.forEach((v, k) => nativeRemotes.push(typeof v === 'string' ? { base: k, name: v } : { name: k, base: (v && v.baseUrl) || '' }));
    } catch (e) { /* ignore */ }
    return { containers, federation: fed, loadedRemotes: Array.from(loaded), nativeRemotes,
             runtime: { mf2: !!W.__FEDERATION__, native: !!W.__NATIVE_FEDERATION__ } };
  }

  // ---------------------------------------------------------------- export
  W.__mfc_collect = () => {
    diffGlobals('', 'diff-final');
    const crossOrigin = collectCss();
    const parserScripts = Array.from(DOC.querySelectorAll('script[src]'))
      .filter((s) => !insertedBy.has(s) && !scriptInserted.has(s))
      .map((s) => s.src);
    const resources = performance.getEntriesByType('resource')
      .map((e) => ({ name: e.name, type: e.initiatorType }));
    return {
      url: location.href,
      events,
      dropped,
      crossOrigin,
      mf: mfEvidence(),
      parserScripts,
      resources,
      baselineSize: baseline.size,
      trapped: trapped.size,
    };
  };
  W.__mfc_events = () => events;
  W.__mfc_names = () => getOwnPropertyNames(W).filter((n) => !baseline.has(n) && !OWN(n) && !/^\d+$/.test(n));
})();
