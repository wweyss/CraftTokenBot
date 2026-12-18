/* GPT Studio — shared music UI (app.html «Музыка и голос» and the landing chart). No inline styles: every look is a class from gs-music.css.
   window.GSMusic = { icon, engine, transport, playerCard, stage, trackDialog, coverClass, fmt }.
   A track item is {id,title,sub,cover,lyrics,url,genre}; an engine is any object shaped like engine() (app.html adapts its global player). */
(function () {
  'use strict';
  var P = {
    play: '<path d="M8 5.5v13l11-6.5z"/>', pause: '<path d="M7 5h3.6v14H7zM13.4 5H17v14h-3.6z"/>',
    prev: '<path d="M7 5v14M19 5.5v13L9.5 12z"/>', next: '<path d="M17 5v14M5 5.5v13L14.5 12z"/>',
    shuffle: '<path d="M3 7h3.5c5 0 5 10 10 10H21M3 17h3.5c1.6 0 2.7-.8 3.6-2M13.6 9c.9-1.2 2-2 3-2H21M18.5 4.5 21 7l-2.5 2.5M18.5 14.5 21 17l-2.5 2.5"/>',
    repeat: '<path d="M4 11V9a3 3 0 0 1 3-3h13M17 3l3 3-3 3M20 13v2a3 3 0 0 1-3 3H4M7 21l-3-3 3-3"/>',
    repeat1: '<path d="M4 11V9a3 3 0 0 1 3-3h13M17 3l3 3-3 3M20 13v2a3 3 0 0 1-3 3H4M7 21l-3-3 3-3M11.5 10.5 13 9.5v5"/>',
    queue: '<path d="M4 7h16M4 12h16M4 17h16"/>', close: '<path d="M6 6l12 12M18 6 6 18"/>',
    download: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19h14"/>',
    share: '<path d="M8.6 13.5l6.8 4M15.4 6.5l-6.8 4"/><circle cx="18" cy="5.5" r="2.5"/><circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="18.5" r="2.5"/>',
    style: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>',
    note: '<path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    wave: '<path d="M3 12v0M7 8v8M11 4v16M15 7v10M19 10v4M22 12v0"/>', text: '<path d="M5 6h14M5 11h14M5 16h9"/>',
    trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"/>'
  };
  var SOLID = { play: 1, pause: 1 };

  function icon(name, size) {
    var s = document.createElement('span');
    s.className = 'gm-i' + (SOLID[name] ? ' solid' : '') + (size ? ' s' + size : '');
    s.setAttribute('aria-hidden', 'true');
    s.innerHTML = '<svg viewBox="0 0 24 24" focusable="false">' + (P[name] || '') + '</svg>';
    return s;
  }
  function setIcon(host, name) { host.textContent = ''; host.append(icon(name)); }
  function h(tag, cls, props) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (props) for (var k in props) {
      if (k === 'text') e.textContent = props[k];
      else if (k in e) e[k] = props[k];
      else e.setAttribute(k, props[k]);
    }
    for (var i = 3; i < arguments.length; i++) { var c = arguments[i]; if (c != null) e.append(c); }
    return e;
  }
  function fmt(s) { if (!isFinite(s) || s < 0) s = 0; s = Math.floor(s); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); }
  function coverClass(seed) { var n = 0, t = String(seed || ''); for (var i = 0; i < t.length; i++) n = (n * 31 + t.charCodeAt(i)) >>> 0; return 'gm-g' + (n % 5); }
  function button(cls, label, ic, fn) {
    var b = h('button', 'gm-b ' + cls, { type: 'button', title: label });
    b.setAttribute('aria-label', label);
    b.append(icon(ic));
    b.onclick = function (e) { e.stopPropagation(); fn(b); };
    return b;
  }
  function cover(item, cls) {
    var c = h('span', 'gm-cv ' + (cls || '') + ' ' + coverClass(item ? item.id || item.title : ''));
    c.append(icon(item && item.voice ? 'mic' : 'note'));
    if (item && item.cover) { var im = h('img', '', { alt: '', loading: 'lazy', decoding: 'async', draggable: false, src: item.cover }); im.onerror = function () { im.remove(); }; c.append(im); }
    return c;
  }

  /* Standalone engine (landing chart): one <audio>, queue, shuffle / repeat. */
  function engine(list) {
    var au = new Audio(), subs = [], tracks = list || [], i = -1, shuffle = false, rep = 'off';
    au.preload = 'none';
    function emit() { subs.slice().forEach(function (f) { f(); }); }
    ['timeupdate', 'play', 'pause', 'loadedmetadata', 'durationchange', 'error'].forEach(function (ev) { au.addEventListener(ev, emit); });
    function go() { var p = au.play(); if (p && p.catch) p.catch(function () {}); }
    function load(n, run) { if (n < 0 || n >= tracks.length) return; i = n; au.src = tracks[n].url; emit(); if (run) go(); }
    function next(manual) {
      var n = tracks.length; if (!n) return;
      if (shuffle && n > 1) { var r; do r = Math.floor(Math.random() * n); while (r === i); load(r, true); return; }
      var k = i + 1;
      if (k >= n) { if (rep === 'all' || manual) k = 0; else { au.pause(); au.currentTime = 0; emit(); return; } }
      load(k, true);
    }
    function toggle() { if (i < 0) load(0, true); else if (au.paused) go(); else au.pause(); }
    au.addEventListener('ended', function () { if (rep === 'one') { au.currentTime = 0; go(); } else next(false); });
    return {
      get tracks() { return tracks; }, get index() { return i < 0 ? 0 : i; }, get playing() { return !au.paused; },
      get time() { return au.currentTime; }, get dur() { return au.duration; }, get shuffle() { return shuffle; }, get repeat() { return rep; },
      setShuffle: function (v) { shuffle = !!v; emit(); }, setRepeat: function (v) { rep = v; emit(); },
      play: function (n) { if (n === i) toggle(); else load(n, true); }, toggle: toggle, next: function () { next(true); },
      prev: function () { if (au.currentTime > 3) { au.currentTime = 0; return; } var n = tracks.length; if (n) load((i - 1 + n) % n, true); },
      seek: function (f) { if (isFinite(au.duration)) au.currentTime = f * au.duration; },
      on: function (fn) { subs.push(fn); return function () { subs = subs.filter(function (x) { return x !== fn; }); }; },
      setTracks: function (t) { tracks = t || []; emit(); }
    };
  }

  /* Seek bar + transport buttons for any engine. o.queue = optional ≡ handler. Returns {el, render}. */
  function transport(eng, o) {
    o = o || {};
    var seek = h('input', 'gm-seek', { type: 'range', min: 0, max: 1000, step: 1, value: 0 }); seek.setAttribute('aria-label', 'Перемотка');
    var cur = h('span', '', { text: '0:00' }), tot = h('span', '', { text: '0:00' }), drag = false;
    seek.oninput = function () { drag = true; seek.style.setProperty('--p', seek.value / 10 + '%'); };
    seek.onchange = function () { eng.seek(seek.value / 1000); drag = false; };
    var sh = button('', 'Перемешать', 'shuffle', function () { eng.setShuffle(!eng.shuffle); });
    var prev = button('', 'Предыдущий', 'prev', function () { eng.prev(); });
    var play = button('play', 'Воспроизвести', 'play', function () { eng.toggle(); });
    var next = button('', 'Следующий', 'next', function () { eng.next(); });
    var rp = button('', 'Повтор', 'repeat', function () { eng.setRepeat(eng.repeat === 'off' ? 'all' : eng.repeat === 'all' ? 'one' : 'off'); });
    var q = o.queue ? button('q', 'Очередь треков', 'queue', function () { o.queue(); }) : null;
    var el = h('div', 'gm-tp', {}, h('div', 'gm-seekrow', {}, cur, seek, tot), h('div', 'gm-ctl', {}, sh, prev, play, next, rp, q));
    var last = '';
    function render() {
      var on = eng.playing, d = eng.dur, f = isFinite(d) && d > 0 ? eng.time / d : 0;
      var k = (on ? 1 : 0) + ':' + (eng.repeat) + ':' + (eng.shuffle ? 1 : 0);
      if (k !== last) {
        last = k;
        setIcon(play, on ? 'pause' : 'play'); play.setAttribute('aria-label', on ? 'Пауза' : 'Воспроизвести');
        setIcon(rp, eng.repeat === 'one' ? 'repeat1' : 'repeat');
        rp.title = 'Повтор: ' + (eng.repeat === 'off' ? 'выкл' : eng.repeat === 'all' ? 'все' : 'один'); rp.setAttribute('aria-label', rp.title);
        sh.setAttribute('aria-pressed', String(eng.shuffle)); rp.setAttribute('aria-pressed', String(eng.repeat !== 'off'));
      }
      if (!drag) { seek.value = String(Math.round(f * 1000)); seek.style.setProperty('--p', f * 100 + '%'); }
      cur.textContent = fmt(eng.time); tot.textContent = fmt(d);
    }
    return { el: el, render: render, queueBtn: q };
  }

  /* The Player card: cover, title, transport; the ≡ button swaps the card interior into the compact track list (and back). */
  function playerCard(eng, o) {
    o = o || {};
    var root = h('div', 'gm-pc');
    var cv = h('button', 'gm-pcv', { type: 'button' }); cv.setAttribute('aria-label', 'Открыть трек');
    var title = h('div', 'gm-pt'), sub = h('div', 'gm-ps');
    var tp = transport(eng, { queue: function () { toggleList(); } });
    var empty = h('div', 'gm-empty', { text: o.empty || 'Здесь появятся ваши треки.' });
    var main = h('div', 'gm-main', {}, cv, h('div', 'gm-meta', {}, title, sub), tp.el);
    var list = h('ul', 'gm-list', { role: 'list' });
    var back = button('q', 'Вернуться к плееру', 'queue', function () { toggleList(); });
    var lst = h('div', 'gm-lview', {}, h('div', 'gm-lhead', {}, h('b', '', { text: o.listTitle || 'Очередь' }), back), list);
    root.append(main, lst, empty);
    function toggleList(force) {
      var open = force === undefined ? !root.classList.contains('is-list') : !!force;
      root.classList.toggle('is-list', open); main.inert = open; lst.inert = !open;
      if (tp.queueBtn) tp.queueBtn.setAttribute('aria-pressed', String(open));
      (open ? back : tp.queueBtn).focus({ preventScroll: true });
    }
    cv.onclick = function () { var t = eng.tracks[eng.index]; if (t && o.onOpen) o.onOpen(t, eng.index); };
    var rows = '', shown = '';
    function render() {
      var tr = eng.tracks, t = tr[eng.index], has = !!t;
      empty.hidden = has; root.classList.toggle('is-empty', !has); if (!has) { root.classList.remove('is-list'); main.inert = lst.inert = true; } else { var lo = root.classList.contains('is-list'); main.inert = lo; lst.inert = !lo; }
      if (!has) return;
      if (shown !== t.id) { shown = t.id; cv.textContent = ''; cv.append(cover(t, 'big')); title.textContent = t.title; sub.textContent = t.sub || ''; }
      tp.render();
      var sig = tr.map(function (x) { return x.id; }).join('|');
      if (sig !== rows) {
        rows = sig; list.textContent = '';
        tr.forEach(function (x, n) {
          var li = h('li', 'gm-row', { tabIndex: 0, role: 'button' }, cover(x, 'sm'), h('span', 'gm-rm', {}, h('span', 'gm-rt', { text: x.title }), h('span', 'gm-rs', { text: x.sub || '' })), h('span', 'gm-ri'));
          li.setAttribute('aria-label', 'Воспроизвести: ' + x.title);
          li.onclick = function () { eng.play(n); };
          li.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); eng.play(n); } };
          list.append(li);
        });
      }
      var cur = list.children;
      for (var n = 0; n < cur.length; n++) {
        var on = n === eng.index, run = on && eng.playing, li = cur[n], ri = li.lastChild, st = run ? 'p' : on ? 'a' : '';
        li.classList.toggle('now', on);
        if (ri.dataset.s !== st) { ri.dataset.s = st; ri.textContent = ''; if (st) ri.append(icon(run ? 'pause' : 'play')); }
      }
    }
    var off = eng.on(render); render();
    return { el: root, render: render, toggleList: toggleList, destroy: off };
  }

  /* 2.5D depth stage: slots = [{key, el}]. CSS scale + opacity by distance from the centre, scroll-snap carousel, native swipe. */
  function stage(slots, o) {
    o = o || {};
    var root = h('div', 'gm-stage'), track = h('div', 'gm-track', { tabIndex: 0, role: 'group' });
    track.setAttribute('aria-label', o.label || 'Карусель');
    var els = slots.map(function (s) { var w = h('div', 'gm-slot', {}, s.el); w.dataset.key = s.key; track.append(w); return w; });
    var act = -1, raf = 0;
    function nearest() {
      var c = track.scrollLeft + track.clientWidth / 2, b = 0, bd = 1e9;
      els.forEach(function (w, i) { var d = Math.abs(w.offsetLeft + w.offsetWidth / 2 - c); if (d < bd) { bd = d; b = i; } });
      return b;
    }
    function paint() {
      raf = 0; var n = nearest(); if (n === act) return; act = n;
      els.forEach(function (w, i) { var d = Math.abs(i - n); w.classList.toggle('d0', d === 0); w.classList.toggle('d1', d === 1); w.setAttribute('aria-current', String(d === 0)); });
      if (o.onFocus) o.onFocus(slots[n].key, n);
    }
    function focus(key, smooth) {
      var i = slots.findIndex(function (s) { return s.key === key; }); if (i < 0) return;
      var w = els[i];
      track.scrollTo({ left: w.offsetLeft + w.offsetWidth / 2 - track.clientWidth / 2, behavior: smooth && !matchMedia('(prefers-reduced-motion: reduce)').matches ? 'smooth' : 'auto' });
      if (!smooth) paint();
    }
    track.addEventListener('scroll', function () { if (!raf) raf = requestAnimationFrame(paint); }, { passive: true });
    els.forEach(function (w, i) {
      w.addEventListener('click', function (e) { if (i !== act) { e.preventDefault(); e.stopPropagation(); focus(slots[i].key, true); } }, true);
    });
    track.addEventListener('keydown', function (e) {
      if (e.target !== track) return;
      var d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0; if (!d) return;
      e.preventDefault(); var n = Math.min(slots.length - 1, Math.max(0, act + d)); focus(slots[n].key, true);
    });
    window.addEventListener('resize', function () { if (root.isConnected && act >= 0) focus(slots[act].key, false); });
    root.append(track);
    var first = o.start || (slots[0] && slots[0].key);
    function mount() { if (root.isConnected) focus(first, false); requestAnimationFrame(function () { if (root.isConnected) focus(first, false); }); }
    return { el: root, focus: focus, mount: mount, active: function () { return act >= 0 ? slots[act].key : null; } };
  }

  /* Track overlay: dialog.mdlg.glassdlg with cover, transport, full lyrics and quick actions ([{label, icon, run, primary}]). */
  function trackDialog(eng, item, actions) {
    var dlg = h('dialog', 'mdlg glassdlg gm-dlg'); dlg.setAttribute('aria-label', item.title);
    var x = h('button', 'cbtn', { type: 'button' }); x.setAttribute('aria-label', 'Закрыть'); x.append(icon('close')); x.onclick = function () { dlg.close(); };
    var tp = transport(eng, {});
    var lyr = item.lyrics && item.lyrics.trim();
    var bar = h('div', 'gm-acts');
    (actions || []).forEach(function (a) {
      var b = h('button', 'btn' + (a.primary ? ' main' : ''), { type: 'button' }); b.append(icon(a.icon), h('span', '', { text: a.label }));
      b.onclick = function () { a.run(dlg); }; bar.append(b);
    });
    dlg.append(h('div', 'gm-dh', {}, cover(item, 'big'), h('div', 'gm-meta', {}, h('h2', '', { text: item.title }), h('div', 'gm-ps', { text: item.sub || '' })), x),
      tp.el, h('div', 'gm-lbl', { text: 'Текст' }), h('pre', 'gm-lyr', { text: lyr || 'Для этого трека текст не сохранён.' }), bar);
    var off = eng.on(tp.render); tp.render();
    dlg.addEventListener('close', function () { off(); dlg.remove(); });
    dlg.addEventListener('click', function (e) { if (e.target === dlg) dlg.close(); });
    document.body.append(dlg); dlg.showModal();
    return dlg;
  }

  window.GSMusic = { icon: icon, setIcon: setIcon, h: h, engine: engine, transport: transport, playerCard: playerCard, stage: stage, trackDialog: trackDialog, coverClass: coverClass, cover: cover, fmt: fmt };
})();
