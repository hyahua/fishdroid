/* Full-viewport effects. The controls here do not call the FishDroid API. */
(function () {
  'use strict';

  const app = document.getElementById('app');
  const canvas = document.getElementById('stormCanvas');
  const toggle = document.getElementById('btnEffects');
  const caption = document.getElementById('spellCaption');
  const claws = document.getElementById('clawMarks');
  const skillbar = document.querySelector('.skillbar');
  const spirits = {
    fire: document.getElementById('fireSpirit'),
    bolt: document.getElementById('boltSpirit')
  };
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const ctx = canvas.getContext('2d');
  const levels = ['full', 'low', 'off'];
  const settings = {
    full: { name:'全开', clickChance:.20, timeout:[7600, 14700] },
    low: { name:'柔和', clickChance:.10, timeout:[15000, 24500] },
    off: { name:'关闭' }
  };
  const preferenceKey = 'fishdroid.dragon-tiger-legend.effects';
  const between = (min, max) => min + Math.random() * (max - min);
  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

  let saved;
  try { saved = localStorage.getItem(preferenceKey); } catch (error) {}
  let level = levels.includes(saved) ? saved : (reducedMotion.matches ? 'low' : 'full');
  let width = 1;
  let height = 1;
  let frame = 0;
  let lastFrame = 0;
  let nextLightning = 0;
  let nextSummon = 0;
  let nextSpirit = 'fire';
  let lastStrike = -Infinity;
  let lastSummon = -Infinity;
  let lightning = null;
  let impact = null;
  let shockwave = null;
  let particles = [];
  let bursts = [];
  let animations = [];

  function enabled() {
    return ctx && !document.hidden && !app.classList.contains('hidden') && level !== 'off';
  }

  function spark(fresh) {
    const warm = Math.random() > .23;
    return {
      x: warm ? between(0, width * .77) : between(width * .57, width),
      y: fresh ? height + 8 : between(0, height),
      vx: between(-10, 16), vy: between(-47, -10), drift: between(0, Math.PI * 2),
      size: between(.55, 2.3), alpha: between(.12, .8), warm
    };
  }

  function resize() {
    if (!ctx) return;
    const rect = canvas.getBoundingClientRect();
    width = Math.round(rect.width) || 1;
    height = Math.round(rect.height) || 1;
    const ratio = Math.min(devicePixelRatio || 1, 1.5, Math.sqrt(2100000 / (width * height)));
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    const count = level === 'full' ? (width > 720 ? 78 : 40) : level === 'low' ? 16 : 0;
    particles = Array.from({ length: count }, () => spark(false));
    lightning = null;
    shockwave = null;
    bursts = [];
  }

  function branch(x, y, endX, endY, steps, sway) {
    const points = [[x, y]];
    for (let i = 1; i < steps; i += 1) {
      const fraction = i / steps;
      points.push([x + (endX - x) * fraction + between(-sway, sway),
        y + (endY - y) * fraction + between(-7, 7)]);
    }
    points.push([endX, endY]);
    return points;
  }

  function strike(time, x, y, distant = false, force = false) {
    if (time - lastStrike < (force ? 850 : 2100)) return false;
    const targetX = clamp(x, 10, width - 10);
    const targetY = clamp(y, height * .12, height - 12);
    const origin = clamp(targetX + between(-.29, .29) * width, 8, width - 8);
    const sway = clamp(width * .043, 12, 39);
    const core = branch(origin, -20, targetX, targetY, 13, sway);
    const forks = [2, 4, 7, 9].map((index, side) => {
      const [startX, startY] = core[index];
      const direction = side % 2 === 0 ? -1 : 1;
      return branch(startX, startY, startX + direction * between(.07, .26) * width,
        Math.min(targetY, startY + between(.11, .28) * height), 5, sway * .42);
    });
    lightning = {
      born: time, targetX, targetY, core, forks,
      power: level === 'low' ? .5 : distant ? .75 : 1
    };
    lastStrike = time;
    return true;
  }

  function trace(points) {
    ctx.beginPath();
    points.forEach(([x, y], index) => { if (index) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
    ctx.stroke();
  }

  function drawLightning(time) {
    if (!lightning) return;
    const phase = (time - lightning.born) / 940;
    if (phase >= 1) { lightning = null; return; }
    const power = (1 - phase) ** 1.7 * lightning.power;

    ctx.save();
    ctx.globalCompositeOperation = 'screen';
    ctx.fillStyle = 'rgba(121,132,255,' + power * .15 + ')';
    ctx.fillRect(0, 0, width, height);
    const halo = ctx.createRadialGradient(lightning.targetX, lightning.targetY, 5,
      lightning.targetX, lightning.targetY, Math.max(width * .44, 210));
    halo.addColorStop(0, 'rgba(200,218,255,' + power * .35 + ')');
    halo.addColorStop(.33, 'rgba(85,86,255,' + power * .19 + ')');
    halo.addColorStop(1, 'transparent');
    ctx.fillStyle = halo;
    ctx.fillRect(0, 0, width, height);

    ctx.globalAlpha = power;
    ctx.shadowBlur = 21;
    ctx.shadowColor = '#7d6efe';
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = '#606fff';
    ctx.lineWidth = 7;
    trace(lightning.core);
    ctx.strokeStyle = '#e5f3ff';
    ctx.lineWidth = 2.2;
    trace(lightning.core);
    ctx.strokeStyle = '#a3baff';
    ctx.lineWidth = 1.3;
    lightning.forks.forEach(trace);
    ctx.restore();
  }

  function drawShockwave(time) {
    if (!shockwave) return;
    const phase = (time - shockwave.born) / 1080;
    if (phase >= 1) { shockwave = null; return; }
    const radius = 14 + Math.hypot(width, height) * .65 * (1 - (1 - phase) ** 2);
    ctx.save();
    ctx.globalCompositeOperation = 'screen';
    ctx.strokeStyle = shockwave.cool ? '#98cfff' : '#ffb858';
    ctx.lineWidth = 5 * (1 - phase);
    ctx.globalAlpha = .68 * (1 - phase);
    ctx.shadowBlur = 14;
    ctx.shadowColor = ctx.strokeStyle;
    for (const ratio of [1, .67, .42]) {
      ctx.beginPath();
      ctx.ellipse(shockwave.x, shockwave.y, radius * ratio, radius * .31 * ratio, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }

  function releaseSparks(time, x, y, cool, count) {
    if (bursts.length > 145) return;
    for (let i = 0; i < count; i += 1) {
      bursts.push({
        x: x + between(-14, 14), y: y + between(-12, 12), size: between(.9, 3),
        vx: between(-310, 310), vy: between(-280, 130), end: time + between(430, 1240), cool
      });
    }
  }

  function animateImpact(time, point) {
    const { x, y, cool } = point;
    shockwave = { born: time, x, y, cool };
    releaseSparks(time, x, y, cool, level === 'full' ? 74 : 27);
    if (cool) strike(time, x, y, false, true);
    if (cool && level === 'full') {
      animations.push(claws.animate([
        { opacity: 0, transform: 'scale(.45)' },
        { opacity: 1, transform: 'scale(1)', offset: .16 },
        { opacity: 0, transform: 'scale(1.17)' }
      ], { duration: 720, easing: 'ease-out' }));
    }
  }

  function drawParticles(time, dt) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < particles.length; i += 1) {
      const p = particles[i];
      p.x += (p.vx + 12 * Math.sin(time / 900 + p.drift)) * dt;
      p.y += p.vy * dt;
      if (p.y < -8) { particles[i] = spark(true); continue; }
      ctx.globalAlpha = p.alpha * (.72 + .28 * Math.sin(time / 330 + p.drift));
      ctx.fillStyle = p.warm ? '#ffa353' : '#b7a1ff';
      ctx.fillRect(p.x, p.y, p.size, p.size * 1.55);
    }
    bursts = bursts.filter((p) => time < p.end);
    for (const p of bursts) {
      ctx.globalAlpha = Math.min(1, (p.end - time) / 820);
      ctx.strokeStyle = p.cool ? '#a7dbff' : '#ffb85e';
      ctx.lineWidth = p.size;
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.vy += dt * 100;
      ctx.lineTo(p.x, p.y);
      ctx.stroke();
    }
    ctx.restore();
  }

  function draw(time) {
    frame = 0;
    if (!enabled()) return;
    const dt = lastFrame ? Math.min(.045, (time - lastFrame) / 1000) : 0;
    lastFrame = time;
    ctx.clearRect(0, 0, width, height);
    if (time >= nextLightning) {
      strike(time, between(width * .13, width * .9), between(height * .58, height * .95), true);
      nextLightning = time + between(...settings[level].timeout);
    }
    if (level === 'full' && time >= nextSummon) {
      summon(nextSpirit, true);
      nextSpirit = nextSpirit === 'fire' ? 'bolt' : 'fire';
      nextSummon = time + between(22200, 33000);
    }
    if (impact && time >= impact.at) {
      animateImpact(time, impact);
      impact = null;
    }
    drawLightning(time);
    drawShockwave(time);
    drawParticles(time, dt);
    frame = requestAnimationFrame(draw);
  }

  function cancelSummon() {
    animations.forEach((animation) => animation.cancel());
    animations = [];
    impact = null;
  }

  function sync() {
    if (!enabled()) {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      lastFrame = 0;
      cancelSummon();
      lightning = null;
      shockwave = null;
      bursts = [];
      if (ctx) ctx.clearRect(0, 0, width, height);
    } else if (!frame) {
      nextLightning = performance.now() + between(level === 'full' ? 3000 : 7900, level === 'full' ? 5700 : 12600);
      nextSummon = performance.now() + 9400;
      frame = requestAnimationFrame(draw);
    }
  }

  function showCaption(label, kind, duration) {
    caption.textContent = label;
    caption.dataset.spell = kind;
    animations.push(caption.animate([
      { opacity: 0, transform: 'translateY(22px) scale(.92)' },
      { opacity: 1, transform: 'translateY(0) scale(1)', offset: .16 },
      { opacity: 1, transform: 'translateY(0)', offset: .69 },
      { opacity: 0, transform: 'translateY(-12px)' }
    ], { duration, easing: 'ease-out' }));
  }

  function summon(kind, ambient = false) {
    const time = performance.now();
    if (!enabled() || time - lastSummon < 850) return;
    if (kind === 'lightning') {
      const x = width * .59;
      const y = height * .78;
      if (strike(time, x, y, false, true)) {
        shockwave = { born:time, x, y, cool:true };
        releaseSparks(time, x, y, true, level === 'full' ? 63 : 24);
        if (!impact) {
          cancelSummon();
          showCaption('天雷降临', kind, 1250);
        }
      }
      return;
    }
    lastSummon = time;
    cancelSummon();
    const cool = kind === 'bolt';
    const wide = width > 700;
    const move = (x, y, angle, scale) => 'translate(' + (x * width) + 'px,' + (y * height) +
      'px) rotate(' + angle + 'deg) scale(' + scale + ')';
    const steps = cool ? [
      { opacity: 0, transform: move(1.05, -.34, -7, .63) },
      { opacity: 1, transform: move(.3, -.23, -5, .85), offset: .26 },
      { opacity: 1, transform: move(-.04, -.04, 2, .99), offset: .51 },
      { opacity: .94, transform: move(-.28, .11, 5, 1.05), offset: .69 },
      { opacity: 0, transform: move(-1.16, .21, 3, 1.08) }
    ] : [
      { opacity: 0, transform: move(-.94, .32, -17, .61) },
      { opacity: 1, transform: move(-.23, .03, -9, .81), offset: .24 },
      { opacity: 1, transform: move(.13, wide ? -.16 : -.13, -12, 1.0), offset: .44 },
      { opacity: 1, transform: move(.49, -.28, -7, .99), offset: .67 },
      { opacity: 0, transform: move(1.26, -.54, -17, .91) }
    ];
    const duration = level === 'low' ? 1450 : cool ? 2060 : 2350;
    animations.push(spirits[kind].animate(steps, { duration, easing: 'cubic-bezier(.21,.63,.64,1)' }));
    if (!ambient) showCaption(cool ? '白虎 · 奔雷破' : '金龙 · 烈焰冲阵', kind, duration);
    impact = { at:time + duration * .45, x:width * (cool ? .45 : .66), y:height * .72, cool };
    nextLightning = Math.max(nextLightning, time + 3800);
    nextSummon = Math.max(nextSummon, time + 13800);
  }

  function apply(next) {
    level = next;
    document.documentElement.dataset.effects = level;
    toggle.dataset.level = level;
    toggle.textContent = '特效 · ' + settings[level].name;
    toggle.setAttribute('aria-label', '特效' + settings[level].name + '，点击切换强度');
    skillbar.querySelectorAll('[data-storm]').forEach((button) => { button.disabled = level === 'off' || !ctx; });
    cancelSummon();
    resize();
    if (level !== 'off') nextLightning = performance.now() + between(...settings[level].timeout);
    sync();
  }

  toggle.addEventListener('click', () => {
    const next = levels[(levels.indexOf(level) + 1) % levels.length];
    apply(next);
    try { localStorage.setItem(preferenceKey, next); } catch (error) {}
  });

  document.addEventListener('click', (event) => {
    const target = event.target.closest('[data-storm]');
    if (target) { summon(target.dataset.storm); return; }
    if (!enabled() || event.detail === 0 || event.target.closest('#btnEffects,input,textarea,select,label,[contenteditable]')) return;
    const time = performance.now();
    if (Math.random() < settings[level].clickChance && strike(time, event.clientX, event.clientY)) {
      shockwave = { born:time, x:event.clientX, y:event.clientY, cool:true };
      releaseSparks(time, event.clientX, event.clientY, true, level === 'full' ? 46 : 18);
    } else if (level === 'full') {
      releaseSparks(time, event.clientX, event.clientY, false, 8);
    }
  });

  document.addEventListener('storm:action', (event) => { summon(event.detail === 'cast' ? 'bolt' : 'fire'); });
  document.addEventListener('visibilitychange', sync);
  window.addEventListener('resize', resize, { passive:true });
  new MutationObserver(sync).observe(app, { attributes:true, attributeFilter:['class'] });
  if (reducedMotion.addEventListener) reducedMotion.addEventListener('change', (event) => {
    if (event.matches && level === 'full') apply('low');
  });
  apply(level);
})();
