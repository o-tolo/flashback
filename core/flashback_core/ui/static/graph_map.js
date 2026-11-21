/* Mapa del grafo de conceptos: lienzo con disposición por niveles (jerarquía) o por fuerzas, sin dependencias. Solo lectura. */
(() => {
  const root = document.querySelector('[data-graph-map]');
  if (!root) return;
  const $ = selector => root.querySelector(selector);
  const canvas = $('[data-gmap-canvas]'), ctx = canvas.getContext('2d');
  const hint = $('[data-gmap-hint]'), legend = $('[data-gmap-legend]'), detail = $('[data-gmap-detail]');
  const list = $('[data-gmap-list]'), count = $('[data-gmap-count]');
  const ui = {search: $('[data-gmap-search]'), course: $('[data-gmap-course]'), color: $('[data-gmap-color]'), labels: $('[data-gmap-labels]'),
              stubs: $('[data-gmap-stubs]'), candidates: $('[data-gmap-candidates]'), orphans: $('[data-gmap-orphans]'),
              layout: $('[data-gmap-layout]'), study: $('[data-gmap-study]'), from: $('[data-gmap-level-from]'), to: $('[data-gmap-level-to]'),
              chain: $('[data-gmap-chain]'), soft: $('[data-gmap-soft]')};
  const status = $('[data-gmap-status]'), colorHelp = $('[data-gmap-color-help]');
  const tabs = [...root.querySelectorAll('[data-gmap-tab]')], panels = [...root.querySelectorAll('[data-gmap-panel]')];
  const LABELS = {
    status: {active: 'Activo', stub: 'Sin definir', candidate: 'Candidato'},
    type: {definition: 'Definición', property: 'Propiedad', procedure: 'Procedimiento', comparison: 'Comparación', formula: 'Fórmula', fact: 'Dato puntual'},
    provenance: {text: 'Con cita del apunte', inferred: 'Deducido de sus hijos', external: 'Conocimiento general'},
    question: {active: 'Pregunta activa', flagged: 'Pregunta marcada', pending_verification: 'Pregunta por verificar', suspended: 'Pregunta suspendida', retired: 'Pregunta retirada', none: 'Sin pregunta'},
    study: {unlocked: 'Desbloqueado', learning: 'En aprendizaje (sin acertar aún)', available: 'Disponible para estrenar', blocked: 'Bloqueado por un prerrequisito', none: 'Sin pregunta activa'}
  };
  const PALETTE = ['#8af1df', '#b6a3e3', '#ffda99', '#9ec5ff', '#ffbcb2', '#bfefad', '#f0a6d8', '#d9d27a'];
  const QCOLOR = {active: '#bfefad', flagged: '#ffbcb2', pending_verification: '#ffda99', suspended: '#9ab9b1', retired: '#7d8f8a', none: '#6f8a84'};
  const SCOLOR = {unlocked: '#bfefad', learning: '#ffda99', available: '#9ec5ff', blocked: '#b6a3e3', none: '#6f8a84'};
  const SX = 64, SY = 54;   // separación entre conceptos en la disposición por niveles

  let data = null, nodes = [], byId = new Map(), edges = [], visible = [], bands = [], levels = 1;
  let view = {x: 0, y: 0, k: 1}, size = {w: 0, h: 0, dpr: 1};
  let hover = null, selected = null, dragging = null, panning = null, alpha = 0, frame = 0, tween = 0, matches = null, soft = null;
  const chains = new Map();
  const reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const levelMode = () => ui.layout.value === 'levels';

  /* ---------- color ---------- */
  function levelColor(level) { const t = levels > 1 ? level / (levels - 1) : 0; return `hsl(${Math.round(172 + 200 * t) % 360}, 72%, ${Math.round(74 - 8 * t)}%)`; }
  function colorKey(n) {
    const mode = ui.color.value;
    if (mode === 'type') return n.type || 'fact';
    if (mode === 'question') return n.question ? n.question.status : 'none';
    if (mode === 'study') return n.study.status;
    if (mode === 'level') return n.level;
    return n.course || '—';
  }
  function colorOf(n) {
    const mode = ui.color.value, key = colorKey(n);
    if (mode === 'question') return QCOLOR[key] || QCOLOR.none;
    if (mode === 'study') return SCOLOR[key] || SCOLOR.none;
    if (mode === 'level') return levelColor(key);
    const keys = mode === 'type' ? Object.keys(LABELS.type) : data.courses;
    const i = keys.indexOf(key);
    return PALETTE[(i < 0 ? keys.length : i) % PALETTE.length];
  }
  function drawLegend() {
    const mode = ui.color.value;
    let items;
    if (mode === 'question') items = Object.keys(QCOLOR).map(k => [QCOLOR[k], LABELS.question[k]]);
    else if (mode === 'study') items = Object.keys(SCOLOR).map(k => [SCOLOR[k], LABELS.study[k]]);
    else if (mode === 'level') items = Array.from({length: Math.min(levels, 12)}, (_, l) => [levelColor(l), l === 0 ? 'Nivel 0 · fundamentos' : `Nivel ${l}`]);
    else if (mode === 'type') items = Object.keys(LABELS.type).map((k, i) => [PALETTE[i % PALETTE.length], LABELS.type[k]]);
    else items = data.courses.map((c, i) => [PALETTE[i % PALETTE.length], c]);
    const COLOR_TITLE = {study: 'Estado de estudio', level: 'Nivel', course: 'Asignatura', type: 'Tipo de concepto', question: 'Estado de la pregunta'};
    const COLOR_HELP = {
      study: 'Verde: ya lo has acertado al menos una vez (desbloqueado). Ámbar: lo has contestado pero nunca acertado. Azul: nuevo y listo para estrenar. Lila: nuevo, pero la app no lo estrena hasta que aciertes un prerrequisito. Gris: sin pregunta activa.',
      level: 'El color cambia con el nivel de la jerarquía: 0 son los fundamentos y cada nivel siguiente depende del anterior.',
      course: 'Un color por asignatura.',
      type: 'Definición, propiedad, procedimiento, comparación, fórmula o dato puntual.',
      question: 'Estado de la pregunta que tiene cada concepto (activa, por verificar, retirada…).'};
    colorHelp.textContent = COLOR_HELP[mode];
    const title = document.createElement('li'); title.className = 'gmap-legend-title'; title.textContent = 'Color: ' + COLOR_TITLE[mode];
    legend.replaceChildren(title, ...items.map(([color, text]) => {
      const li = document.createElement('li'), dot = document.createElement('i'); dot.style.background = color;
      li.append(dot, document.createTextNode(text)); return li;
    }));
    const note = document.createElement('li'); note.className = 'gmap-note';
    note.textContent = mode === 'study' ? 'Punto relleno = desbloqueado · anillo = aún no' : 'Punto relleno = tiene pregunta activa · anillo = no la tiene';
    legend.append(note);
  }
  const isFilled = n => ui.color.value === 'study' ? n.study.status === 'unlocked' : !!(n.question && n.question.status === 'active');

  /* ---------- datos y filtros ---------- */
  function build() {
    levels = Math.max(1, data.levels || 1);
    nodes = data.nodes.map((n, i) => ({...n, i, x: 0, y: 0, vx: 0, vy: 0, out: [], inc: [], deg: 0, r: 4, pos: 0, order: 0}));
    byId = new Map(nodes.map(n => [n.id, n]));
    edges = [];
    for (const e of data.edges) {
      const s = byId.get(e.s), t = byId.get(e.t);
      if (!s || !t) continue;
      edges.push({s, t}); s.out.push(t); t.inc.push(s);
    }
    for (const n of nodes) { n.deg = n.out.length + n.inc.length; n.r = 3.5 + Math.min(9, Math.sqrt(n.deg) * 1.7); }
    // posición inicial para la disposición por fuerzas: un anillo por asignatura para que el reposo sea rápido
    const groups = data.courses.length || 1;
    nodes.forEach(n => {
      const g = Math.max(0, data.courses.indexOf(n.course)), a = Math.random() * Math.PI * 2, r = 60 + Math.random() * 260;
      n.x = Math.cos(g / groups * Math.PI * 2) * 220 + Math.cos(a) * r; n.y = Math.sin(g / groups * Math.PI * 2) * 220 + Math.sin(a) * r;
    });
  }
  function norm(s) { return (s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); }
  function passesStudy(n, kind) {
    const s = n.study;
    if (!kind) return true;
    if (kind === 'reviewed') return (s.reps || 0) > 0;
    if (kind === 'failed') return s.last_correct === false;
    return s.status === kind;
  }
  function applyFilters(relayoutNow, instant) {
    const q = norm(ui.search.value.trim()), course = ui.course.value, kind = ui.study.value;
    const from = +ui.from.value || 0, to = ui.to.value === '' ? levels : +ui.to.value;
    const dimOthers = ui.soft.checked && !!kind;
    visible = nodes.filter(n =>
      (!course || n.course === course) && (n.status !== 'stub' || ui.stubs.checked) && (n.status !== 'candidate' || ui.candidates.checked) &&
      (ui.orphans.checked || n.deg > 0) && (dimOthers || passesStudy(n, kind)) && n.level >= from && n.level <= to);
    soft = dimOthers ? new Set(visible.filter(n => passesStudy(n, kind))) : null;
    const shown = new Set(visible);
    for (const n of nodes) n.shown = shown.has(n);
    matches = q ? new Set(visible.filter(n => norm(n.name).includes(q) || norm(n.claim).includes(q))) : null;
    if (selected && !selected.shown) show(null);
    if (relayoutNow) relayout(instant);
    renderList();
    summarize(kind, course, from, to);
    draw();
  }
  function summarize(kind, course, from, to) {
    const pool = soft ? visible.filter(n => soft.has(n)) : visible;
    const parts = [];
    if (course) parts.push(`asignatura ${course}`);
    if (kind) parts.push(`«${ui.study.selectedOptions[0].textContent}»${soft ? ' (resto atenuado)' : ''}`);
    if (from > 0 || to < levels - 1) parts.push(from === to ? `solo el nivel ${from}` : `niveles ${from} a ${to}`);
    if (!ui.orphans.checked) parts.push('sin los conceptos sin enlaces');
    status.textContent = `Se ven ${pool.length} de ${nodes.length} conceptos` + (parts.length ? ' · filtros: ' + parts.join(', ') : ' · sin filtros') + '.';
  }
  function levelName(l) { return l === 0 ? 'Nivel 0 · fundamentos' : `Nivel ${l}`; }
  function dot(n) { const i = document.createElement('i'); i.className = 'gmap-dot'; i.style.background = SCOLOR[n.study.status] || SCOLOR.none; i.title = LABELS.study[n.study.status]; return i; }
  function renderList() {
    const pool = (matches ? visible.filter(n => matches.has(n)) : visible).filter(n => !soft || soft.has(n));
    const byLevel = levelMode();
    pool.sort(byLevel ? ((a, b) => a.level - b.level || a.name.localeCompare(b.name)) : ((a, b) => b.deg - a.deg || a.name.localeCompare(b.name)));
    const unlocked = pool.filter(n => n.study.status === 'unlocked').length;
    count.textContent = `${pool.length} concepto${pool.length === 1 ? '' : 's'}${matches ? ' encontrados' : ' visibles'} · ${unlocked} desbloqueado${unlocked === 1 ? '' : 's'}`;
    const max = 300, rows = [];
    let last = -1;
    for (const n of pool.slice(0, max)) {
      if (byLevel && n.level !== last) { last = n.level; const h = document.createElement('li'); h.className = 'gmap-level'; h.textContent = levelName(n.level); rows.push(h); }
      const li = document.createElement('li'), b = document.createElement('button');
      b.type = 'button'; b.dataset.id = n.id; b.append(dot(n), document.createTextNode(n.name));
      if (selected === n) b.setAttribute('aria-current', 'true');
      li.append(b); rows.push(li);
    }
    if (pool.length > max) { const li = document.createElement('li'); li.className = 'gmap-more'; li.textContent = `…y ${pool.length - max} más: afina los filtros o la búsqueda.`; rows.push(li); }
    list.replaceChildren(...rows);
  }

  /* ---------- disposición por niveles ---------- */
  function layoutLevels() {
    const byLevel = new Map();
    for (const n of visible) (byLevel.get(n.level) || byLevel.set(n.level, []).get(n.level)).push(n);
    const order = [...byLevel.keys()].sort((a, b) => a - b);
    const courseIndex = c => Math.max(0, data.courses.indexOf(c));
    for (const l of order) {
      const arr = byLevel.get(l);
      arr.sort((a, b) => courseIndex(a.course) - courseIndex(b.course) || a.name.localeCompare(b.name));
      arr.forEach((n, i) => { n.pos = (i + .5) / arr.length; });
    }
    // varias pasadas por el baricentro de los vecinos para acercar cada concepto a lo que necesita y a lo que lo necesita
    const sweep = (levelsToSweep, neighbours) => {
      for (const l of levelsToSweep) {
        const arr = byLevel.get(l);
        for (const n of arr) { const ps = neighbours(n).filter(m => m.shown); n.bary = ps.length ? ps.reduce((s, m) => s + m.pos, 0) / ps.length : n.pos; }
        arr.sort((a, b) => a.bary - b.bary || a.pos - b.pos);
        arr.forEach((n, i) => { n.pos = (i + .5) / arr.length; });
      }
    };
    for (let it = 0; it < 4; it++) { sweep(order.slice(1), n => n.inc); sweep(order.slice(0, -1).reverse(), n => n.out); }
    let y = 0; bands = [];
    for (const l of order) {
      const arr = byLevel.get(l), rowsNeeded = Math.ceil(arr.length / Math.max(6, Math.ceil(Math.sqrt(arr.length * 3))));
      const per = Math.ceil(arr.length / rowsNeeded), top = y;
      arr.forEach((n, i) => {
        const r = Math.floor(i / per), c = i % per, inRow = Math.min(per, arr.length - r * per);
        n.tx = (c - (inRow - 1) / 2) * SX; n.ty = top + 34 + r * SY; n.order = i;
      });
      y = top + 34 + (rowsNeeded - 1) * SY + 48;
      bands.push({level: l, y0: top, y1: y - 12, count: arr.length});
    }
  }
  function glide() {
    cancelAnimationFrame(tween);
    for (const n of visible) { n.sx = n.x; n.sy = n.y; }
    if (reduced) { for (const n of visible) { n.x = n.tx; n.y = n.ty; } fit(); return; }
    let t = 0;
    const step = () => {
      t = Math.min(1, t + .07);
      const e = t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      for (const n of visible) { n.x = n.sx + (n.tx - n.sx) * e; n.y = n.sy + (n.ty - n.sy) * e; }
      draw();
      if (t < 1) tween = requestAnimationFrame(step); else fit();
    };
    tween = requestAnimationFrame(step);
  }
  function relayout(instant) {
    cancelAnimationFrame(tween);
    if (levelMode()) {
      alpha = 0; layoutLevels();
      if (instant) { for (const n of visible) { n.x = n.tx; n.y = n.ty; } fit(); } else glide();
    } else {
      bands = []; alpha = 1;
      if (instant) { for (let i = 0; i < 120; i++) tick(); fit(); }
      kick(); setTimeout(fit, instant ? 1800 : 400);
    }
  }

  /* ---------- simulación de fuerzas (rejilla espacial para la repulsión) ---------- */
  function tick() {
    const nodesOn = visible, cell = 120, grid = new Map();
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
  }
  function kick() {
    if (frame || levelMode()) return;
    const step = () => {
      frame = 0;
      for (let i = 0; i < 2 && alpha > 0.015; i++) tick();
      draw();
      if ((alpha > 0.015 || dragging) && !levelMode()) frame = requestAnimationFrame(step);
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
    const trim = !levelMode() && pts.length > 40;   // en la disposición libre se ignoran los nodos sueltos más lejanos
    const q = (values, p) => values.slice().sort((a, b) => a - b)[Math.min(values.length - 1, Math.max(0, Math.floor(values.length * p)))];
    const xs = pts.map(n => n.x), ys = pts.map(n => n.y), lo = trim ? .03 : 0, hi = trim ? .97 : 1;
    const x0 = q(xs, lo), x1 = q(xs, hi), y0 = q(ys, lo), y1 = q(ys, hi);
    const pad = 40, k = Math.min((size.w - pad * 2) / Math.max(x1 - x0, 1), (size.h - pad * 2) / Math.max(y1 - y0, 1), 2.5);
    view.k = Math.max(0.05, k); view.x = size.w / 2 - (x0 + x1) / 2 * view.k; view.y = size.h / 2 - (y0 + y1) / 2 * view.k;
    draw();
  }
  /* cadena completa: todo lo que necesita (hacia arriba) y todo lo que depende de él (hacia abajo) */
  function chainOf(n) {
    if (chains.has(n)) return chains.get(n);
    const set = new Set([n]);
    for (const dir of ['inc', 'out']) {
      const stack = [n];
      while (stack.length) for (const m of stack.pop()[dir]) if (!set.has(m)) { set.add(m); stack.push(m); }
    }
    chains.set(n, set); return set;
  }
  function focusSet() {
    const f = selected || hover;
    if (!f) return null;
    return ui.chain.checked ? chainOf(f) : new Set([f, ...f.out, ...f.inc]);
  }
  function drawBands() {
    ctx.font = '11px "IBM Plex Sans", system-ui, sans-serif'; ctx.textAlign = 'left';
    bands.forEach((b, i) => {
      const y0 = b.y0 * view.k + view.y, y1 = b.y1 * view.k + view.y;
      if (y1 < 0 || y0 > size.h) return;
      ctx.fillStyle = i % 2 ? 'rgba(255,255,255,.018)' : 'rgba(138,241,223,.035)'; ctx.fillRect(0, y0, size.w, y1 - y0);
      ctx.fillStyle = 'rgba(138,241,223,.55)'; ctx.fillRect(0, y0, size.w, 1);
      const label = `${levelName(b.level)} · ${b.count}`;
      ctx.lineWidth = 3; ctx.strokeStyle = 'rgba(11,32,31,.9)'; ctx.strokeText(label, 10, Math.max(y0, 0) + 15);
      ctx.fillStyle = '#9fc8bf'; ctx.fillText(label, 10, Math.max(y0, 0) + 15);
    });
  }
  function draw() {
    if (!data) return;
    ctx.setTransform(size.dpr, 0, 0, size.dpr, 0, 0);
    ctx.clearRect(0, 0, size.w, size.h);
    if (levelMode()) drawBands();
    const focus = focusSet(), dim = focus || matches, anchor = selected || hover;
    const inFocus = n => (focus ? focus.has(n) : true) && (matches ? matches.has(n) || (focus && focus.has(n)) : true) && (soft ? soft.has(n) : true);
    ctx.lineWidth = 1;
    for (const e of edges) {
      if (!e.s.shown || !e.t.shown) continue;
      const [x1, y1] = toScreen(e.s), [x2, y2] = toScreen(e.t);
      if ((x1 < -20 && x2 < -20) || (y1 < -20 && y2 < -20) || (x1 > size.w + 20 && x2 > size.w + 20) || (y1 > size.h + 20 && y2 > size.h + 20)) continue;
      const hot = focus && (ui.chain.checked ? focus.has(e.s) && focus.has(e.t) : (e.s === anchor || e.t === anchor));
      ctx.strokeStyle = hot ? 'rgba(138,241,223,.9)' : dim ? 'rgba(113,150,141,.08)' : 'rgba(113,150,141,.32)';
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
      if (isFilled(n)) { ctx.fillStyle = color; ctx.fill(); }
      else { ctx.fillStyle = 'rgba(16,35,35,.85)'; ctx.fill(); ctx.strokeStyle = color; ctx.lineWidth = 2; if (n.status === 'stub') ctx.setLineDash([3, 2]); ctx.stroke(); ctx.setLineDash([]); }
      if (n === selected || n === hover) { ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, r + 3, 0, Math.PI * 2); ctx.stroke(); }
      else if (matches && matches.has(n)) { ctx.strokeStyle = '#ffda99'; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.arc(x, y, r + 3, 0, Math.PI * 2); ctx.stroke(); }
      ctx.globalAlpha = 1;
      const showLabel = mode === 'all' ? on : mode === 'none' ? (n === selected || n === hover)
        : n === selected || n === hover || (focus && focus.has(n) && focus.size < 40) || (matches && matches.has(n)) || (!dim && (view.k > 1.15 || (view.k > .6 && n.deg >= 5) || n.deg >= 12));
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
  const when = iso => iso ? new Date(iso).toLocaleString('es-ES', {dateStyle: 'medium', timeStyle: 'short'}) : '—';
  function studyBlock(n) {
    const s = n.study, d = document.createElement('div'); d.className = 'gmap-group';
    const t = document.createElement('h3'); t.textContent = 'Estudio'; d.append(t);
    const p = document.createElement('p'); p.className = 'gmap-study';
    const head = document.createElement('strong'); head.textContent = LABELS.study[s.status]; head.style.color = SCOLOR[s.status];
    p.append(head);
    if (s.status === 'unlocked' || s.status === 'learning') {
      const lines = [`Repasada ${s.reps} ${s.reps === 1 ? 'vez' : 'veces'}, ${s.lapses} ${s.lapses === 1 ? 'fallo' : 'fallos'}`,
        `Última respuesta: ${s.last_correct === true ? 'correcta' : s.last_correct === false ? 'fallada' : '—'}`,
        `Último repaso: ${when(s.last_review)}`, `Próximo repaso: ${when(s.due)}`];
      if (s.unlocked_at) lines.push(`Desbloqueada el ${when(s.unlocked_at)}`);
      for (const line of lines) { p.append(document.createElement('br'), document.createTextNode(line)); }
    } else if (s.status === 'blocked') {
      p.append(document.createElement('br'), document.createTextNode('Algún prerrequisito aún no se ha acertado nunca: la app no la estrena hasta entonces.'));
    }
    d.append(p); return d;
  }
  function show(n, center, always) {
    selected = n;
    if (n) showTab('concept');
    if (!n) { detail.replaceChildren(Object.assign(document.createElement('p'), {className: 'empty', textContent: 'Selecciona un concepto del mapa o de la lista para leerlo aquí.'})); draw(); renderList(); return; }
    const box = document.createElement('div'); box.className = 'gmap-detail';
    const h = document.createElement('h2'); h.textContent = n.name;
    const tags = document.createElement('p'); tags.className = 'gmap-tags';
    for (const t of [levelName(n.level), LABELS.status[n.status], n.type && LABELS.type[n.type], n.course, n.provenance && LABELS.provenance[n.provenance]].filter(Boolean)) {
      const s = document.createElement('span'); s.className = 'tag'; s.textContent = t; tags.append(s);
    }
    const claim = document.createElement('p'); claim.className = 'gmap-claim';
    claim.textContent = n.claim || 'Este concepto aún no tiene definición: otros conceptos lo citan y está pendiente de definirse.';
    box.append(h, tags, claim);
    if (n.study.status !== 'none' || n.question) box.append(studyBlock(n));
    const group = (title, items) => {
      if (!items.length) return;
      const d = document.createElement('div'); d.className = 'gmap-group'; const t = document.createElement('h3'); t.textContent = title; d.append(t);
      const ul = document.createElement('div'); ul.className = 'gmap-chips'; items.slice().sort((a, b) => a.level - b.level || a.name.localeCompare(b.name)).forEach(m => ul.append(link(m))); d.append(ul); box.append(d);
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
    if (center && n.shown) {
      const [x, y] = toScreen(n);
      if (always || x < 40 || y < 40 || x > size.w - 40 || y > size.h - 40) { view.x += size.w / 2 - x; view.y += size.h / 2 - y; }
    }
    renderList(); draw();
    const current = list.querySelector('[aria-current]'); if (current && always) current.scrollIntoView({block: 'nearest'});
  }

  /* ---------- pestañas del panel lateral ---------- */
  function showTab(name) {
    for (const t of tabs) t.setAttribute('aria-selected', String(t.dataset.gmapTab === name));
    for (const p of panels) p.hidden = p.dataset.gmapPanel !== name;
  }
  for (const t of tabs) t.addEventListener('click', () => showTab(t.dataset.gmapTab));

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
    canvas.focus({preventScroll: true});
    if (n && !levelMode()) { dragging = n; dragging.moved = false; }
    else panning = {x: event.clientX, y: event.clientY, vx: view.x, vy: view.y, moved: false, node: n};   // por niveles los conceptos no se arrastran
  });
  canvas.addEventListener('pointermove', event => {
    const [px, py] = point(event);
    if (dragging) {
      const [wx, wy] = toWorld(px, py); dragging.moved = true; dragging.x = wx; dragging.y = wy; alpha = Math.max(alpha, .25); kick(); draw();
    } else if (panning) {
      if (Math.abs(event.clientX - panning.x) + Math.abs(event.clientY - panning.y) > 3) panning.moved = true;
      if (panning.moved) { view.x = panning.vx + event.clientX - panning.x; view.y = panning.vy + event.clientY - panning.y; draw(); }
    } else {
      const n = pick(px, py);
      if (n !== hover) { hover = n; canvas.style.cursor = n ? 'pointer' : 'grab'; draw(); }
    }
  });
  canvas.addEventListener('pointerup', () => {
    if (dragging) { const n = dragging, moved = n.moved; dragging = null; if (!moved) show(n, false); }
    else if (panning) { const p = panning; panning = null; if (!p.moved) show(p.node || null); }
  });
  canvas.addEventListener('wheel', event => {
    event.preventDefault();
    const [px, py] = point(event), [wx, wy] = toWorld(px, py), k = Math.max(.05, Math.min(6, view.k * Math.exp(-event.deltaY * 0.0015)));
    view.k = k; view.x = px - wx * k; view.y = py - wy * k; draw();
  }, {passive: false});
  canvas.addEventListener('pointerleave', () => { if (hover) { hover = null; draw(); } });
  /* recorrido con el teclado: ↑ prerrequisito, ↓ dependiente, ←/→ vecino del mismo nivel */
  const nearest = (items, from) => items.length ? items.reduce((best, m) => Math.abs(m.x - from.x) < Math.abs(best.x - from.x) ? m : best) : null;
  canvas.tabIndex = 0;
  canvas.addEventListener('keydown', event => {
    if (event.key === 'Escape') { show(null); return; }
    const dir = {ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right'}[event.key];
    if (!dir) return;
    event.preventDefault();
    if (!selected) {
      const first = visible.slice().sort((a, b) => a.level - b.level || a.order - b.order || a.x - b.x)[0];
      if (first) show(first, true, true);
      return;
    }
    let next = null;
    if (dir === 'up') next = nearest(selected.inc.filter(m => m.shown), selected);
    else if (dir === 'down') next = nearest(selected.out.filter(m => m.shown), selected);
    else {
      const key = levelMode() ? (m => m.order) : (m => m.x);
      const peers = visible.filter(m => m.level === selected.level).sort((a, b) => key(a) - key(b)), i = peers.indexOf(selected);
      next = peers[i + (dir === 'right' ? 1 : -1)] || null;
    }
    if (next) show(next, true, true);
  });
  const choose = event => { const b = event.target.closest('button[data-id]'); if (b && byId.get(b.dataset.id)) show(byId.get(b.dataset.id), true, true); };
  detail.addEventListener('click', choose); list.addEventListener('click', choose);
  let debounce = 0;
  ui.search.addEventListener('input', () => { clearTimeout(debounce); debounce = setTimeout(() => applyFilters(false), 120); });
  for (const key of ['course', 'stubs', 'candidates', 'orphans', 'study']) ui[key].addEventListener('change', () => applyFilters(true));
  for (const key of ['from', 'to']) ui[key].addEventListener('change', () => {
    if (+ui.from.value > +ui.to.value) { if (key === 'from') ui.to.value = ui.from.value; else ui.from.value = ui.to.value; }
    applyFilters(true);
  });
  ui.layout.addEventListener('change', () => applyFilters(true));
  ui.color.addEventListener('change', () => { drawLegend(); draw(); renderList(); });
  ui.labels.addEventListener('change', draw); ui.chain.addEventListener('change', draw);
  $('[data-gmap-fit]').addEventListener('click', fit);
  function defaults() {
    ui.search.value = ''; ui.course.value = data.courses[0] || ''; ui.study.value = ''; ui.layout.value = 'levels'; ui.color.value = 'study'; ui.labels.value = 'auto';
    ui.orphans.checked = false; ui.stubs.checked = true; ui.candidates.checked = false; ui.chain.checked = true; ui.soft.checked = false;
    ui.from.value = '0'; ui.to.value = String(levels - 1);
  }
  $('[data-gmap-reset]').addEventListener('click', () => { defaults(); show(null); drawLegend(); applyFilters(true); });
  ui.soft.addEventListener('change', () => applyFilters(false));
  window.addEventListener('resize', resize);

  fetch(root.dataset.url, {credentials: 'same-origin', headers: {Accept: 'application/json'}})
    .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
    .then(json => {
      data = json;
      if (!data.nodes.length) { hint.textContent = 'Aún no hay conceptos. Se extraen con «flashback-core graph extract» y el Worker.'; return; }
      for (const c of data.courses) ui.course.append(new Option(c, c));
      build();
      for (let l = 0; l < levels; l++) { ui.from.append(new Option(l === 0 ? '0 · fundamentos' : String(l), l)); ui.to.append(new Option(l === 0 ? '0 · fundamentos' : String(l), l)); }
      defaults(); drawLegend(); resize(); applyFilters(true, true); canvas.style.cursor = 'grab';
    })
    .catch(error => { hint.textContent = 'No se pudo cargar el grafo (' + error.message + ').'; });
})();
