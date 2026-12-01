"""Fixed, reviewed in-page scripts used for inventory and DOM/CSS layout auditing.

These are static strings owned by TestPilot. AI output is never evaluated as code.
"""

SELECTOR_HELPER = r"""
const __tpEsc = (s) => (window.CSS && CSS.escape) ? CSS.escape(s) : String(s).replace(/[^a-zA-Z0-9_-]/g, c => '\\' + c);
function __tpSel(el) {
  if (!el || el.nodeType !== 1) return '';
  if (el.id && document.querySelectorAll('#' + __tpEsc(el.id)).length === 1) return '#' + __tpEsc(el.id);
  const tid = el.getAttribute('data-testid');
  if (tid) return `[data-testid="${tid.replace(/"/g, '\\"')}"]`;
  const parts = [];
  let cur = el;
  while (cur && cur.nodeType === 1 && parts.length < 5) {
    if (cur.id && document.querySelectorAll('#' + __tpEsc(cur.id)).length === 1) { parts.unshift('#' + __tpEsc(cur.id)); break; }
    let p = cur.tagName.toLowerCase();
    const name = cur.getAttribute('name');
    if (name && ['input','select','textarea','button'].includes(p)) {
      p += `[name="${name.replace(/"/g, '\\"')}"]`;
    } else if (cur.parentElement) {
      const sib = [...cur.parentElement.children].filter(c => c.tagName === cur.tagName);
      if (sib.length > 1) p += `:nth-of-type(${sib.indexOf(cur) + 1})`;
    }
    parts.unshift(p);
    cur = cur.parentElement;
    if (cur === document.body || cur === document.documentElement) { parts.unshift(cur.tagName.toLowerCase()); break; }
  }
  return parts.join(' > ');
}
function __tpVisible(el) {
  const st = getComputedStyle(el);
  if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}
function __tpText(el) { return (el.innerText || el.textContent || el.getAttribute('aria-label') || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 120); }
// Approximate accessible name (aria-label > aria-labelledby > visible text > title/alt/value), untruncated up to 300
// chars so role locators with exact names match the element instead of failing on shortened display text.
function __tpName(el) {
  const norm = (s) => (s || '').trim().replace(/\s+/g, ' ');
  const al = norm(el.getAttribute('aria-label'));
  if (al) return al.slice(0, 300);
  const lb = el.getAttribute('aria-labelledby');
  if (lb) { const t = norm(lb.split(/\s+/).map(id => { const n = document.getElementById(id); return n ? n.textContent : ''; }).join(' ')); if (t) return t.slice(0, 300); }
  const txt = norm(el.innerText || el.textContent);
  if (txt) return txt.slice(0, 300);
  const img = el.querySelector && el.querySelector('img[alt]');
  return norm(el.getAttribute('title') || (img && img.getAttribute('alt')) || el.value).slice(0, 300);
}
function __tpHasLabel(el) {
  if (el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.getAttribute('title')) return true;
  if (el.id && document.querySelector(`label[for="${el.id.replace(/"/g, '\\"')}"]`)) return true;
  return !!el.closest('label');
}
"""

INVENTORY_JS = "() => {" + SELECTOR_HELPER + r"""
  const cap = (arr, n) => arr.slice(0, n);
  const links = cap([...document.querySelectorAll('a[href]')].map(a => ({
    href: a.href, raw: a.getAttribute('href'), text: __tpText(a), name: __tpName(a), selector: __tpSel(a),
    in_nav: !!a.closest('nav,[role=navigation],header'), rel: a.rel || '', target: a.target || '',
    visible: __tpVisible(a)
  })), 400);
  const buttons = cap([...document.querySelectorAll('button,[role=button],input[type=submit],input[type=button],input[type=reset]')].map(b => ({
    selector: __tpSel(b), text: __tpText(b), name: __tpName(b), type: (b.getAttribute('type') || (b.tagName === 'BUTTON' ? 'submit' : '')).toLowerCase(),
    role: b.getAttribute('role') || '', in_form: !!(b.form || b.closest('form')), tag: b.tagName.toLowerCase(),
    aria_expanded: b.getAttribute('aria-expanded'), aria_controls: b.getAttribute('aria-controls'),
    aria_haspopup: b.getAttribute('aria-haspopup'), disabled: !!b.disabled, visible: __tpVisible(b)
  })), 200);
  const forms = cap([...document.forms].map(f => ({
    selector: __tpSel(f), id: f.id || '', action: f.getAttribute('action') || '', method: (f.getAttribute('method') || 'get').toLowerCase(),
    role: f.getAttribute('role') || '', novalidate: f.noValidate,
    inputs: [...f.querySelectorAll('input,select,textarea')].filter(i => (i.type || '') !== 'hidden').slice(0, 40).map(i => ({
      selector: __tpSel(i), tag: i.tagName.toLowerCase(), type: (i.type || '').toLowerCase(), name: i.name || '', id: i.id || '',
      required: !!i.required, has_label: __tpHasLabel(i), minlength: i.minLength > 0 ? i.minLength : null,
      maxlength: i.maxLength > 0 ? i.maxLength : null, pattern: i.getAttribute('pattern'), autocomplete: i.getAttribute('autocomplete') || '',
      placeholder: i.getAttribute('placeholder') || ''
    })),
    submit_text: (() => { const s = f.querySelector('[type=submit],button:not([type])'); return s ? __tpText(s) : ''; })()
  })), 30);
  const sel = (q, n, f) => cap([...document.querySelectorAll(q)].map(f || (e => ({ selector: __tpSel(e), text: __tpText(e), visible: __tpVisible(e) }))), n);
  const tabs = sel('[role=tab]', 50, e => ({ selector: __tpSel(e), text: __tpText(e), name: __tpName(e), selected: e.getAttribute('aria-selected'), controls: e.getAttribute('aria-controls'), visible: __tpVisible(e) }));
  const dialogs = sel('[role=dialog],[role=alertdialog],dialog', 20, e => ({ selector: __tpSel(e), label: e.getAttribute('aria-label') || '', visible: __tpVisible(e) }));
  const details = sel('details > summary', 30);
  const selects = sel('select', 30, e => ({ selector: __tpSel(e), options: [...e.options].slice(0, 20).map(o => o.value), has_label: __tpHasLabel(e), visible: __tpVisible(e) }));
  const checkboxes = sel('input[type=checkbox]', 50, e => ({ selector: __tpSel(e), checked: e.checked, has_label: __tpHasLabel(e), visible: __tpVisible(e) }));
  const radios = sel('input[type=radio]', 50, e => ({ selector: __tpSel(e), name: e.name, checked: e.checked, has_label: __tpHasLabel(e), visible: __tpVisible(e) }));
  const navs = sel('nav,[role=navigation]', 10, e => ({ selector: __tpSel(e), label: e.getAttribute('aria-label') || '', links: e.querySelectorAll('a[href]').length, visible_links: [...e.querySelectorAll('a[href]')].filter(__tpVisible).length, visible: __tpVisible(e) }));
  const disclosures = sel('[aria-expanded]:not([role=tab])', 40, e => ({ selector: __tpSel(e), text: __tpText(e), expanded: e.getAttribute('aria-expanded'), controls: e.getAttribute('aria-controls'), visible: __tpVisible(e) }));
  const pagination = sel('nav[aria-label*="aginat"] a, .pagination a, a[rel=next], a[rel=prev]', 20, e => ({ selector: __tpSel(e), text: __tpText(e), href: e.href || '' }));
  const search = sel('[role=search] input, input[type=search]', 10, e => ({ selector: __tpSel(e), visible: __tpVisible(e) }));
  const uploads = sel('input[type=file]', 10, e => ({ selector: __tpSel(e), accept: e.accept || '', multiple: e.multiple }));
  const cookie = sel('[id*=cookie i],[class*=cookie i],[id*=consent i],[class*=consent i],[aria-label*=cookie i]', 5);
  const meta = {
    title: document.title, lang: document.documentElement.lang || '',
    description: (document.querySelector('meta[name=description]') || {}).content || '',
    canonical: (document.querySelector('link[rel=canonical]') || {}).href || '',
    robots: (document.querySelector('meta[name=robots]') || {}).content || '',
    h1: [...document.querySelectorAll('h1')].slice(0, 5).map(h => __tpText(h)),
    headings: document.querySelectorAll('h1,h2,h3,h4,h5,h6').length,
    images: document.images.length, iframes: document.querySelectorAll('iframe').length,
    hash_routes: links.filter(l => (l.raw || '').startsWith('#/')).map(l => l.href).slice(0, 50)
  };
  return { meta, links, buttons, forms, tabs, dialogs, details, selects, checkboxes, radios, navs, disclosures, pagination, search, uploads, cookie };
}"""

LAYOUT_AUDIT_JS = "(opts) => {" + SELECTOR_HELPER + r"""
  const out = [];
  // layout viewport (mobile emulation can widen innerWidth to fit overflowing content)
  const vw = document.documentElement.clientWidth || window.innerWidth, vh = document.documentElement.clientHeight || window.innerHeight;
  const docW = document.documentElement.scrollWidth;
  const rectOf = (el) => { const r = el.getBoundingClientRect(); return { x: Math.round(r.left + scrollX), y: Math.round(r.top + scrollY), w: Math.round(r.width), h: Math.round(r.height) }; };
  const fixedLike = (el) => { for (let c = el; c && c !== document.body; c = c.parentElement) { const p = getComputedStyle(c).position; if (p === 'fixed' || p === 'sticky') return true; } return false; };
  const inHScroll = (el) => { for (let c = el.parentElement; c && c !== document.body; c = c.parentElement) { const ox = getComputedStyle(c).overflowX; if ((ox === 'auto' || ox === 'scroll') && c.scrollWidth > c.clientWidth) return true; } return false; };
  // 1. horizontal overflow and culprits
  if (docW > vw + 2) {
    const culprits = [...document.body.querySelectorAll('*')].filter(e => { const r = e.getBoundingClientRect(); return r.right > vw + 2 && r.width > 0 && __tpVisible(e) && !inHScroll(e); })
      .filter(e => !e.parentElement || e.parentElement.getBoundingClientRect().right <= vw + 2)
      .slice(0, 5).map(e => ({ selector: __tpSel(e), width: Math.round(e.getBoundingClientRect().width), right: Math.round(e.getBoundingClientRect().right) }));
    out.push({ type: 'horizontal_overflow', selector: culprits.length ? culprits[0].selector : 'html', rect: culprits.length ? null : null,
      detail: { scroll_width: docW, viewport_width: vw, culprits } });
  }
  // 2. overlapping text
  const textEls = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
  while (walker.nextNode() && textEls.length < 600) {
    const el = walker.currentNode;
    if (['SCRIPT','STYLE','NOSCRIPT','SVG','svg'].includes(el.tagName)) continue;
    const hasText = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 1);
    if (!hasText || !__tpVisible(el) || fixedLike(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    textEls.push({ el, r });
  }
  let overlaps = 0;
  for (let i = 0; i < textEls.length && overlaps < 10; i++) {
    for (let j = i + 1; j < textEls.length && overlaps < 10; j++) {
      const a = textEls[i], b = textEls[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      const ix = Math.max(0, Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left));
      const iy = Math.max(0, Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top));
      const inter = ix * iy;
      const minArea = Math.min(a.r.width * a.r.height, b.r.width * b.r.height);
      if (inter > 0 && inter / minArea > 0.25 && iy > 6) {
        overlaps++;
        out.push({ type: 'overlap', selector: __tpSel(a.el), rect: rectOf(a.el),
          detail: { other_selector: __tpSel(b.el), other_rect: rectOf(b.el), overlap_ratio: +(inter / minArea).toFixed(2),
                    text_a: __tpText(a.el).slice(0, 60), text_b: __tpText(b.el).slice(0, 60) } });
      }
    }
  }
  // 3. clipping / truncation
  let clipped = 0;
  for (const { el } of textEls) {
    if (clipped >= 10) break;
    const st = getComputedStyle(el);
    const hidden = ['hidden','clip'].includes(st.overflowX) || ['hidden','clip'].includes(st.overflow);
    if (hidden && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 2) && el.clientWidth > 0) {
      clipped++;
      out.push({ type: st.textOverflow === 'ellipsis' ? 'truncation_ellipsis' : 'clipping', selector: __tpSel(el), rect: rectOf(el),
        detail: { scroll_width: el.scrollWidth, client_width: el.clientWidth, scroll_height: el.scrollHeight, client_height: el.clientHeight, text: __tpText(el).slice(0, 80) } });
    }
  }
  // 4. interactive controls: off-screen, invisible-but-focusable, small touch targets
  const controls = [...document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[tabindex]:not([tabindex="-1"])')].slice(0, 800);
  let off = 0, small = 0, invis = 0;
  for (const el of controls) {
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || el.closest('[hidden],[aria-hidden=true]') || el.disabled) continue;
    const r = el.getBoundingClientRect();
    if ((r.width === 0 || r.height === 0)) {
      if (el.tabIndex >= 0 && invis < 5 && !el.closest('details:not([open])') && el.tagName !== 'A') { invis++; out.push({ type: 'invisible_control', selector: __tpSel(el), rect: rectOf(el), detail: { tag: el.tagName.toLowerCase() } }); }
      continue;
    }
    if (parseFloat(st.opacity) === 0 && el.tabIndex >= 0 && invis < 5 && el.type !== 'checkbox' && el.type !== 'radio' && el.type !== 'file') {
      invis++; out.push({ type: 'invisible_control', selector: __tpSel(el), rect: rectOf(el), detail: { tag: el.tagName.toLowerCase(), opacity: 0 } }); continue;
    }
    if ((r.right > vw + 1 || r.left < -1) && !inHScroll(el) && !fixedLike(el) && off < 10) {
      off++; out.push({ type: 'offscreen_control', selector: __tpSel(el), rect: rectOf(el), detail: { left: Math.round(r.left), right: Math.round(r.right), viewport_width: vw, text: __tpText(el).slice(0, 60) } });
    }
    if (opts && opts.touch && small < 15) {
      const inlineLink = el.tagName === 'A' && getComputedStyle(el).display === 'inline' && el.parentElement && __tpText(el.parentElement).length > __tpText(el).length + 10;
      if (!inlineLink && (r.width < 24 || r.height < 24) && !['checkbox','radio'].includes(el.type)) {
        small++; out.push({ type: 'small_touch_target', selector: __tpSel(el), rect: rectOf(el), detail: { width: Math.round(r.width), height: Math.round(r.height), minimum: 24, text: __tpText(el).slice(0, 40) } });
      }
    }
  }
  // 5. images: broken and distorted
  for (const img of [...document.images].slice(0, 300)) {
    if (!img.currentSrc && !img.getAttribute('src')) continue;
    const st = getComputedStyle(img);
    if (st.display === 'none') continue;
    if (img.complete && img.naturalWidth === 0) {
      out.push({ type: 'broken_image', selector: __tpSel(img), rect: rectOf(img), detail: { src: img.currentSrc || img.src, alt: img.alt } });
      continue;
    }
    const r = img.getBoundingClientRect();
    if (img.naturalWidth > 0 && r.width > 20 && r.height > 20 && (st.objectFit === 'fill' || !st.objectFit) && !/\.svg(\?|$)/i.test(img.currentSrc || '')) {
      const nat = img.naturalWidth / img.naturalHeight, ren = r.width / r.height;
      const dev = Math.abs(nat - ren) / nat;
      if (dev > 0.15) out.push({ type: 'distorted_image', selector: __tpSel(img), rect: rectOf(img), detail: { natural_ratio: +nat.toFixed(2), rendered_ratio: +ren.toFixed(2), deviation: +dev.toFixed(2), src: img.currentSrc } });
    }
  }
  // 6. navigation usability
  for (const nav of [...document.querySelectorAll('nav,[role=navigation]')].slice(0, 10)) {
    const links = [...nav.querySelectorAll('a[href]')];
    if (!links.length) continue;
    const vis = links.filter(__tpVisible).length;
    if (vis === 0) {
      const toggle = [...document.querySelectorAll('[aria-controls],[aria-expanded],button')].some(b => __tpVisible(b) && /menu|nav|☰/i.test((b.getAttribute('aria-label') || '') + __tpText(b) + (b.getAttribute('aria-controls') || '')));
      if (!toggle) out.push({ type: 'unusable_menu', selector: __tpSel(nav), rect: rectOf(nav), detail: { links: links.length, visible_links: 0 } });
    }
  }
  return { viewport: { width: vw, height: vh }, document: { width: docW, height: document.documentElement.scrollHeight }, issues: out };
}"""

FORM_VALIDITY_JS = """(sel) => {
  const f = document.querySelector(sel);
  if (!f) return { found: false };
  const els = [...(f.elements || [])].filter(e => e.willValidate);
  return { found: true, valid: f.checkValidity ? f.checkValidity() : null,
           invalid: els.filter(e => !e.checkValidity()).map(e => ({ name: e.name || e.id || e.tagName.toLowerCase(), message: e.validationMessage })) };
}"""

ELEMENT_SAFETY_JS = """(el) => {
  const a = el.closest('a[href]');
  const form = el.form || el.closest('form');
  return {
    tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(), role: el.getAttribute('role') || '',
    href: a ? a.href : null, target: a ? (a.target || '') : '', in_form: !!form,
    form_method: form ? (form.getAttribute('method') || 'get').toLowerCase() : null,
    text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 120),
    aria_expanded: el.getAttribute('aria-expanded'), aria_controls: el.getAttribute('aria-controls'),
    aria_haspopup: el.getAttribute('aria-haspopup'), is_summary: el.tagName === 'SUMMARY',
    onclick: el.hasAttribute('onclick'), input_type: el.type || '', autocomplete: el.getAttribute('autocomplete') || ''
  };
}"""

PERF_INIT_JS = r"""
(() => {
  if (window.__tpPerf) return;
  const P = window.__tpPerf = { lcp: null, cls: 0, longtasks: [], fcp: null };
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) P.lcp = e.renderTime || e.loadTime || e.startTime; }).observe({ type: 'largest-contentful-paint', buffered: true }); } catch (e) {}
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) P.cls += e.value; }).observe({ type: 'layout-shift', buffered: true }); } catch (e) {}
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) P.longtasks.push([e.startTime, e.duration]); }).observe({ type: 'longtask', buffered: true }); } catch (e) {}
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) if (e.name === 'first-contentful-paint') P.fcp = e.startTime; }).observe({ type: 'paint', buffered: true }); } catch (e) {}
})();
"""

PERF_COLLECT_JS = r"""() => {
  const P = window.__tpPerf || {};
  const nav = performance.getEntriesByType('navigation')[0];
  const res = performance.getEntriesByType('resource');
  const fcpEntry = performance.getEntriesByName('first-contentful-paint')[0];
  const fcp = P.fcp != null ? P.fcp : (fcpEntry ? fcpEntry.startTime : null);
  let tbt = null;
  if (P.longtasks && fcp != null) { tbt = 0; for (const [s, d] of P.longtasks) if (s >= fcp && d > 50) tbt += d - 50; }
  const byType = {};
  let transfer = 0, decoded = 0;
  for (const r of res) { const t = r.initiatorType || 'other'; byType[t] = (byType[t] || 0) + 1; transfer += r.transferSize || 0; decoded += r.decodedBodySize || 0; }
  const slow = res.filter(r => r.duration > 1000).sort((a, b) => b.duration - a.duration).slice(0, 10).map(r => ({ url: r.name.slice(0, 300), duration_ms: Math.round(r.duration), type: r.initiatorType }));
  return {
    supports: { lcp: PerformanceObserver.supportedEntryTypes ? PerformanceObserver.supportedEntryTypes.includes('largest-contentful-paint') : false,
                cls: PerformanceObserver.supportedEntryTypes ? PerformanceObserver.supportedEntryTypes.includes('layout-shift') : false,
                longtask: PerformanceObserver.supportedEntryTypes ? PerformanceObserver.supportedEntryTypes.includes('longtask') : false },
    lcp_ms: P.lcp != null ? Math.round(P.lcp) : null, cls: P.cls != null ? +P.cls.toFixed(4) : null,
    fcp_ms: fcp != null ? Math.round(fcp) : null, tbt_ms: tbt != null ? Math.round(tbt) : null,
    ttfb_ms: nav ? Math.round(nav.responseStart - nav.startTime) : null,
    dom_content_loaded_ms: nav ? Math.round(nav.domContentLoadedEventEnd - nav.startTime) : null,
    load_ms: nav && nav.loadEventEnd > 0 ? Math.round(nav.loadEventEnd - nav.startTime) : null,
    request_count: res.length + 1, resources_by_type: byType,
    transfer_bytes: transfer + (nav ? nav.transferSize || 0 : 0), decoded_bytes: decoded + (nav ? nav.decodedBodySize || 0 : 0),
    document_bytes: nav ? nav.decodedBodySize || 0 : null, slow_requests: slow
  };
}"""
