/* Mapa del grafo de conceptos: lienzo con disposición por fuerzas (sin dependencias). Solo lectura. */
(() => {
  const root = document.querySelector('[data-graph-map]');
  if (!root) return;
  const $ = selector => root.querySelector(selector);
  const canvas = $('[data-gmap-canvas]'), ctx = canvas.getContext('2d');
  const hint = $('[data-gmap-hint]'), legend = $('[data-gmap-legend]'), detail = $('[data-gmap-detail]');
  const list = $('[data-gmap-list]'), count = $('[data-gmap-count]');
  const ui = {search: $('[data-gmap-search]'), course: $('[data-gmap-course]'), color: $('[data-gmap-color]'), labels: $('[data-gmap-labels]'),
              stubs: $('[data-gmap-stubs]'), candidates: $('[data-gmap-candidates]'), orphans: $('[data-gmap-orphans]')};
  const LABELS = {
    status: {active: 'Activo', stub: 'Sin definir', candidate: 'Candidato'},
    type: {definition: 'Definición', property: 'Propiedad', procedure: 'Procedimiento', comparison: 'Comparación', formula: 'Fórmula', fact: 'Dato puntual'},
    provenance: {text: 'Con cita del apunte', inferred: 'Deducido de sus hijos', external: 'Conocimiento general'},
    question: {active: 'Pregunta activa', flagged: 'Pregunta marcada', pending_verification: 'Pregunta por verificar', suspended: 'Pregunta suspendida', retired: 'Pregunta retirada', none: 'Sin pregunta'}
  };
  const PALETTE = ['#8af1df', '#b6a3e3', '#ffda99', '#9ec5ff', '#ffbcb2', '#bfefad', '#f0a6d8', '#d9d27a'];
  const QCOLOR = {active: '#bfefad', flagged: '#ffbcb2', pending_verification: '#ffda99', suspended: '#9ab9b1', retired: '#7d8f8a', none: '#6f8a84'};

  let data = null, nodes = [], byId = new Map(), edges = [], visible = [];
  let view = {x: 0, y: 0, k: 1}, size = {w: 0, h: 0, dpr: 1};
  let hover = null, selected = null, dragging = null, panning = null, alpha = 0, frame = 0, matches = null;
  const reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function colorKey(n) {
    const mode = ui.color.value;
    if (mode === 'type') return n.type || 'fact';
    if (mode === 'question') return n.question ? n.question.status : 'none';
    return n.course || '—';
  }
  function colorOf(n) {
    const mode = ui.color.value, key = colorKey(n);
    if (mode === 'question') return QCOLOR[key] || QCOLOR.none;
    const keys = mode === 'type' ? Object.keys(LABELS.type) : data.courses;
    const i = keys.indexOf(key);
    return PALETTE[(i < 0 ? keys.length : i) % PALETTE.length];
  }
  function drawLegend() {
    const mode = ui.color.value;
    const keys = mode === 'question' ? Object.keys(QCOLOR) : mode === 'type' ? Object.keys(LABELS.type) : data.courses;
    legend.replaceChildren(...keys.map(key => {
      const li = document.createElement('li');
      const dot = document.createElement('i'); dot.style.background = mode === 'question' ? QCOLOR[key] : PALETTE[keys.indexOf(key) % PALETTE.length];
      li.append(dot, document.createTextNode(mode === 'question' ? LABELS.question[key] : mode === 'type' ? LABELS.type[key] : key));
      return li;
    }));
    const note = document.createElement('li'); note.className = 'gmap-note'; note.textContent = 'Relleno = tiene pregunta activa · anillo = no la tiene';
    legend.append(note);
  }

  /* ---------- datos y filtros ---------- */
  function build() {
    nodes = data.nodes.map((n, i) => ({...n, i, x: 0, y: 0, vx: 0, vy: 0, out: [], inc: [], deg: 0, r: 4}));
    byId = new Map(nodes.map(n => [n.id, n]));
    edges = [];
    for (const e of data.edges) {
      const s = byId.get(e.s), t = byId.get(e.t);
      if (!s || !t) continue;
      edges.push({s, t}); s.out.push(t); t.inc.push(s);
    }
    for (const n of nodes) { n.deg = n.out.length + n.inc.length; n.r = 3.5 + Math.min(9, Math.sqrt(n.deg) * 1.7); }
    // posición inicial: un anillo por asignatura para que el reposo sea rápido
    const groups = data.courses.length || 1;
    nodes.forEach(n => {
      const g = Math.max(0, data.courses.indexOf(n.course)), a = Math.random() * Math.PI * 2, r = 60 + Math.random() * 260;
      n.x = Math.cos(g / groups * Math.PI * 2) * 220 + Math.cos(a) * r; n.y = Math.sin(g / groups * Math.PI * 2) * 220 + Math.sin(a) * r;
    });
  }
  function norm(s) { return (s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); }
  function applyFilters(relayout) {
    const q = norm(ui.search.value.trim()), course = ui.course.value;
    visible = nodes.filter(n =>
      (!course || n.course === course) && (n.status !== 'stub' || ui.stubs.checked) && (n.status !== 'candidate' || ui.candidates.checked) &&
      (ui.orphans.checked || n.deg > 0));
    const shown = new Set(visible);
    for (const n of nodes) n.shown = shown.has(n);
    matches = q ? new Set(visible.filter(n => norm(n.name).includes(q) || norm(n.claim).includes(q))) : null;
    renderList();
    if (relayout) { alpha = 1; kick(); }
    draw();
  }
  function renderList() {
    const pool = (matches ? visible.filter(n => matches.has(n)) : visible).slice().sort((a, b) => b.deg - a.deg || a.name.localeCompare(b.name));
    count.textContent = `${pool.length} concepto${pool.length === 1 ? '' : 's'}${matches ? ' encontrados' : ' visibles'}`;
    const max = 300;
    list.replaceChildren(...pool.slice(0, max).map(n => {
      const li = document.createElement('li'), b = document.createElement('button');
      b.type = 'button'; b.textContent = n.name; b.dataset.id = n.id;
      if (selected === n) b.setAttribute('aria-current', 'true');
      li.append(b); return li;
    }));
    if (pool.length > max) { const li = document.createElement('li'); li.className = 'gmap-more'; li.textContent = `…y ${pool.length - max} más: afina la búsqueda.`; list.append(li); }
  }

  /* ---------- simulación de fuerzas (rejilla espacial para la repulsión) ---------- */
  function tick() {
    const nodesOn = visible, n = nodesOn.length, cell = 120, grid = new Map();
    for (const a of nodesOn) {
      a.fx = 0; a.fy = 0;
      const key = Math.floor(a.x / cell) + ',' + Math.floor(a.y / cell);
      (grid.get(key) || grid.set(key, []).get(key)).push(a);
    }
    for (const a of nodesOn) {
      const cx = Math.floor(a.x / cell), cy = Math.floor(a.y / cell);
      for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) {
        for (const b of grid.get((cx + dx) + ',' + (cy + dy)) || []) {
          if (b.i <= a.i) continue;
          let ex = a.x - b.x, ey = a.y - b.y, d2 = ex * ex + ey * ey;
          if (d2 > cell * cell) continue;
          if (d2 < 1) { ex = Math.random() - .5; ey = Math.random() - .5; d2 = 1; }
          const d = Math.sqrt(d2), f = 1500 / d2 + (a.r + b.r > d ? 2 : 0);
          a.fx += ex / d * f; a.fy += ey / d * f; b.fx -= ex / d * f; b.fy -= ey / d * f;
        }
      }
    }
    for (const e of edges) {
      if (!e.s.shown || !e.t.shown) continue;
      const ex = e.t.x - e.s.x, ey = e.t.y - e.s.y, d = Math.sqrt(ex * ex + ey * ey) || 1, f = (d - 70) * 0.04;
      e.s.fx += ex / d * f; e.s.fy += ey / d * f; e.t.fx -= ex / d * f; e.t.fy -= ey / d * f;
    }
    for (const a of nodesOn) {
      const g = a.deg ? 0.006 : 0.02; a.fx -= a.x * g; a.fy -= a.y * g;            // gravedad suave hacia el centro
      if (a === dragging) { a.vx = a.vy = 0; continue; }
      a.vx = (a.vx + a.fx * alpha) * 0.6; a.vy = (a.vy + a.fy * alpha) * 0.6;
      a.x += a.vx; a.y += a.vy;
    }
    alpha *= 0.985;
    return n;
  }
  function kick() {
    if (frame) return;
    const step = () => {
      frame = 0;
      for (let i = 0; i < 2 && alpha > 0.015; i++) tick();
      draw();
      if (alpha > 0.015 || dragging) frame = requestAnimationFrame(step);
    };
    if (reduced) { for (let i = 0; i < 400 && alpha > 0.015; i++) tick(); draw(); return; }
    frame = requestAnimationFrame(step);
  }

  /* ---------- dibujo ---------- */
  function resize() {
    const rect = canvas.getBoundingClientRect();
    size = {w: rect.width, h: rect.height, dpr: window.devicePixelRatio || 1};
    canvas.width = Math.round(size.w * size.dpr); canvas.height = Math.round(size.h * size.dpr);
    draw();
  }
  const toScreen = n => [(n.x * view.k) + view.x, (n.y * view.k) + view.y];
  const toWorld = (px, py) => [(px - view.x) / view.k, (py - view.y) / view.k];
  function fit() {
    const pts = visible.length ? visible : nodes;
    if (!pts.length) return;
    const q = (values, p) => values.slice().sort((a, b) => a - b)[Math.min(values.length - 1, Math.max(0, Math.floor(values.length * p)))];
    const xs = pts.map(n => n.x), ys = pts.map(n => n.y), lo = pts.length > 40 ? .03 : 0, hi = pts.length > 40 ? .97 : 1;
    const x0 = q(xs, lo), x1 = q(xs, hi), y0 = q(ys, lo), y1 = q(ys, hi);
    const pad = 40, k = Math.min((size.w - pad * 2) / Math.max(x1 - x0, 1), (size.h - pad * 2) / Math.max(y1 - y0, 1), 2.5);
    view.k = Math.max(0.05, k); view.x = size.w / 2 - (x0 + x1) / 2 * view.k; view.y = size.h / 2 - (y0 + y1) / 2 * view.k;
    draw();
  }
  function focusSet() {
    const f = selected || hover;
    if (!f) return null;
    return new Set([f, ...f.out, ...f.inc]);
  }
  function draw() {
    if (!data) return;
    ctx.setTransform(size.dpr, 0, 0, size.dpr, 0, 0);
    ctx.clearRect(0, 0, size.w, size.h);
    const focus = focusSet(), dim = focus || matches;
    const inFocus = n => (focus ? focus.has(n) : true) && (matches ? matches.has(n) || (focus && focus.has(n)) : true);
    ctx.lineWidth = 1;
    for (const e of edges) {
      if (!e.s.shown || !e.t.shown) continue;
      const [x1, y1] = toScreen(e.s), [x2, y2] = toScreen(e.t);
      if ((x1 < -20 && x2 < -20) || (y1 < -20 && y2 < -20) || (x1 > size.w + 20 && x2 > size.w + 20) || (y1 > size.h + 20 && y2 > size.h + 20)) continue;
      const hot = focus && (e.s === (selected || hover) || e.t === (selected || hover));
      ctx.strokeStyle = hot ? 'rgba(138,241,223,.9)' : dim ? 'rgba(113,150,141,.10)' : 'rgba(113,150,141,.32)';
      ctx.lineWidth = hot ? 1.6 : 1;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      if (hot) {  // flecha hacia el concepto que necesita el prerrequisito
        const a = Math.atan2(y2 - y1, x2 - x1), r = e.t.r * Math.max(.6, Math.min(view.k, 2)) + 3;
        const tx = x2 - Math.cos(a) * r, ty = y2 - Math.sin(a) * r;
        ctx.fillStyle = 'rgba(138,241,223,.95)'; ctx.beginPath(); ctx.moveTo(tx, ty);
        ctx.lineTo(tx - Math.cos(a - .45) * 8, ty - Math.sin(a - .45) * 8); ctx.lineTo(tx - Math.cos(a + .45) * 8, ty - Math.sin(a + .45) * 8); ctx.closePath(); ctx.fill();
      }
    }
    const mode = ui.labels.value, labelled = [];
    for (const n of visible) {
      const [x, y] = toScreen(n);
      if (x < -30 || y < -30 || x > size.w + 30 || y > size.h + 30) continue;
      const r = n.r * Math.max(.55, Math.min(view.k, 2.2)), on = inFocus(n), color = colorOf(n);
      ctx.globalAlpha = on ? 1 : .18;
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2);
      const filled = n.question && n.question.status === 'active';
      if (filled) { ctx.fillStyle = color; ctx.fill(); }
      else { ctx.fillStyle = 'rgba(16,35,35,.85)'; ctx.fill(); ctx.strokeStyle = color; ctx.lineWidth = 2; if (n.status === 'stub') ctx.setLineDash([3, 2]); ctx.stroke(); ctx.setLineDash([]); }
      if (n === selected || n === hover) { ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, r + 3, 0, Math.PI * 2); ctx.stroke(); }
      else if (matches && matches.has(n)) { ctx.strokeStyle = '#ffda99'; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.arc(x, y, r + 3, 0, Math.PI * 2); ctx.stroke(); }
      ctx.globalAlpha = 1;
      const showLabel = mode === 'all' ? on : mode === 'none' ? (n === selected || n === hover)
        : n === selected || n === hover || (focus && focus.has(n)) || (matches && matches.has(n)) || (!dim && (view.k > 1.15 || (view.k > .6 && n.deg >= 5) || n.deg >= 12));
      if (showLabel && on) labelled.push([n, x, y + r + 11]);
    }
    ctx.font = '12px "IBM Plex Sans", system-ui, sans-serif'; ctx.textAlign = 'center'; ctx.lineJoin = 'round';
    const taken = [];
    labelled.sort((a, b) => (b[0] === selected || b[0] === hover) - (a[0] === selected || a[0] === hover) || b[0].deg - a[0].deg);
    for (const [n, x, y] of labelled) {
      const text = n.name.length > 38 ? n.name.slice(0, 37) + '…' : n.name, w = ctx.measureText(text).width;
      const box = [x - w / 2 - 2, y - 11, x + w / 2 + 2, y + 3], key = n === selected || n === hover;
      if (!key && mode !== 'all' && taken.some(t => box[0] < t[2] && box[2] > t[0] && box[1] < t[3] && box[3] > t[1])) continue;
      taken.push(box);
      ctx.lineWidth = 3.5; ctx.strokeStyle = 'rgba(11,32,31,.95)'; ctx.strokeText(text, x, y);
      ctx.fillStyle = key ? '#ffffff' : '#edf8f4'; ctx.fillText(text, x, y);
    }
    hint.hidden = true;
  }

  /* ---------- detalle ---------- */
  function link(n, label) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'gmap-chip'; b.textContent = label || n.name; b.dataset.id = n.id; return b;
  }
  function show(n, center) {
    selected = n;
    if (!n) { detail.replaceChildren(Object.assign(document.createElement('p'), {className: 'empty', textContent: 'Selecciona un concepto del mapa o de la lista para leerlo aquí.'})); draw(); renderList(); return; }
    const box = document.createElement('div'); box.className = 'gmap-detail';
    const h = document.createElement('h2'); h.textContent = n.name;
    const tags = document.createElement('p'); tags.className = 'gmap-tags';
    for (const t of [LABELS.status[n.status], n.type && LABELS.type[n.type], n.course, n.provenance && LABELS.provenance[n.provenance]].filter(Boolean)) {
      const s = document.createElement('span'); s.className = 'tag'; s.textContent = t; tags.append(s);
    }
    const claim = document.createElement('p'); claim.className = 'gmap-claim';
    claim.textContent = n.claim || 'Este concepto aún no tiene definición: otros conceptos lo citan y está pendiente de definirse.';
    box.append(h, tags, claim);
    const group = (title, items) => {
      if (!items.length) return;
      const d = document.createElement('div'); d.className = 'gmap-group'; const t = document.createElement('h3'); t.textContent = title; d.append(t);
      const ul = document.createElement('div'); ul.className = 'gmap-chips'; items.slice().sort((a, b) => a.name.localeCompare(b.name)).forEach(m => ul.append(link(m))); d.append(ul); box.append(d);
    };
    group(`Necesita saber antes (${n.inc.length})`, n.inc);
    group(`Hace falta para (${n.out.length})`, n.out);
    if (n.question) {
      const p = document.createElement('p'), a = document.createElement('a'); a.href = '/ui/questions/' + encodeURIComponent(n.question.id);
      a.textContent = 'Ver su pregunta'; p.append(a, document.createTextNode(` · ${LABELS.question[n.question.status]}`)); p.className = 'gmap-question'; box.append(p);
    } else {
      const p = document.createElement('p'); p.className = 'gmap-question'; p.textContent = 'Sin pregunta todavía.'; box.append(p);
    }
    detail.replaceChildren(box);
    if (center && n.shown) { const [x, y] = toScreen(n); if (x < 40 || y < 40 || x > size.w - 40 || y > size.h - 40) { view.x += size.w / 2 - x; view.y += size.h / 2 - y; } }
    renderList(); draw();
  }

  /* ---------- interacción ---------- */
  function pick(px, py) {
    let best = null, bestD = Infinity;
    for (const n of visible) {
      const [x, y] = toScreen(n), r = Math.max(8, n.r * Math.max(.55, Math.min(view.k, 2.2)) + 3), d = (x - px) ** 2 + (y - py) ** 2;
      if (d < r * r && d < bestD) { best = n; bestD = d; }
    }
    return best;
  }
  const point = event => { const rect = canvas.getBoundingClientRect(); return [event.clientX - rect.left, event.clientY - rect.top]; };
  canvas.addEventListener('pointerdown', event => {
    const [px, py] = point(event), n = pick(px, py); canvas.setPointerCapture(event.pointerId);
    if (n) { dragging = n; dragging.moved = false; } else panning = {x: event.clientX, y: event.clientY, vx: view.x, vy: view.y, moved: false};
  });
  canvas.addEventListener('pointermove', event => {
    const [px, py] = point(event);
    if (dragging) {
      const [wx, wy] = toWorld(px, py); dragging.moved = true; dragging.x = wx; dragging.y = wy; alpha = Math.max(alpha, .25); kick(); draw();
    } else if (panning) {
      panning.moved = true; view.x = panning.vx + event.clientX - panning.x; view.y = panning.vy + event.clientY - panning.y; draw();
    } else {
      const n = pick(px, py);
      if (n !== hover) { hover = n; canvas.style.cursor = n ? 'pointer' : 'grab'; draw(); }
    }
  });
  canvas.addEventListener('pointerup', event => {
    if (dragging) { const n = dragging, moved = n.moved; dragging = null; if (!moved) show(n, false); }
    else if (panning) { if (!panning.moved) show(null); panning = null; }
  });
  canvas.addEventListener('wheel', event => {
    event.preventDefault();
    const [px, py] = point(event), [wx, wy] = toWorld(px, py), k = Math.max(.05, Math.min(6, view.k * Math.exp(-event.deltaY * 0.0015)));
    view.k = k; view.x = px - wx * k; view.y = py - wy * k; draw();
  }, {passive: false});
  canvas.addEventListener('pointerleave', () => { if (hover) { hover = null; draw(); } });
  canvas.tabIndex = 0;
  canvas.addEventListener('keydown', event => { if (event.key === 'Escape') show(null); });
  const choose = event => { const b = event.target.closest('button[data-id]'); if (b && byId.get(b.dataset.id)) show(byId.get(b.dataset.id), true); };
  detail.addEventListener('click', choose); list.addEventListener('click', choose);
  let debounce = 0;
  ui.search.addEventListener('input', () => { clearTimeout(debounce); debounce = setTimeout(() => applyFilters(false), 120); });
  for (const key of ['course', 'stubs', 'candidates', 'orphans']) ui[key].addEventListener('change', () => { applyFilters(true); setTimeout(fit, 400); });
  ui.color.addEventListener('change', () => { drawLegend(); draw(); }); ui.labels.addEventListener('change', draw);
  $('[data-gmap-fit]').addEventListener('click', fit);
  window.addEventListener('resize', resize);

  fetch(root.dataset.url, {credentials: 'same-origin', headers: {Accept: 'application/json'}})
    .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(json => {
      data = json;
      if (!data.nodes.length) { hint.textContent = 'Aún no hay conceptos. Se extraen con «flashback-core graph extract» y el Worker.'; return; }
      for (const c of data.courses) ui.course.append(new Option(c, c));
      build(); drawLegend(); resize(); applyFilters(false);
      alpha = 1; for (let i = 0; i < 120; i++) tick();   // disposición previa para no ver el caos inicial
      fit(); kick(); canvas.style.cursor = 'grab';
      setTimeout(fit, 1800);
    })
    .catch(error => { hint.textContent = 'No se pudo cargar el grafo (' + error.message + ').'; });
})();
