/* Ambient effects are confined to the banner and never send game commands. */
(function () {
  'use strict';

  const hero = document.getElementById('storm');
  const canvas = document.getElementById('stormCanvas');
  const toggle = document.getElementById('btnEffects');
  const ctx = canvas.getContext('2d');
  const spirits = {
    fire: document.getElementById('fireSpirit'),
    bolt: document.getElementById('boltSpirit')
  };
  const caption = document.getElementById('spellCaption');
  const claws = document.getElementById('clawMarks');
  const media = matchMedia('(prefers-reduced-motion: reduce)');
  const levels = ['full', 'low', 'off'];
  const labels = { full: '全开', low: '柔和', off: '关闭' };
  const storageKey = 'fishdroid.dragon-tiger.effects';

  let stored;
  try { stored = localStorage.getItem(storageKey); } catch (error) {}
  let level = levels.includes(stored) ? stored : (media.matches ? 'off' : 'full');
  let visible = false;
  let width = 1;
  let height = 1;
  let frame = 0;
  let lastFrame = 0;
  let nextLightning = 0;
  let lastBurst = -Infinity;
  let particles = [];
  let burst = [];
  let lightning = null;
  let nextSummon = 0;
  let nextSpirit = 'fire';
  let impact = null;
  let shockwave = null;
  let spellAnimations = [];

  const between = (lo, hi) => lo + Math.random() * (hi - lo);

  function spark(fresh, cool) {
    const x = cool ? between(width * .62, width) : between(0, width * .42);
    return {
      x, y: fresh ? between(height * .9, height * 1.08) : between(0, height),
      vx: between(-12, 12), vy: between(-38, -11), drift: between(0, Math.PI * 2),
      size: between(.5, 1.9), alpha: between(.2, .85), cool
    };
  }

  function resize() {
    const box = hero.getBoundingClientRect();
    if (!box.width || !box.height || !ctx) return;
    width = box.width;
    height = box.height;
    const scale = Math.min(devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    const count = level === 'full' ? (width > 650 ? 49 : 30) : level === 'low' ? 13 : 0;
    particles = Array.from({ length: count }, (_, i) => spark(false, i % 4 === 0));
    lightning = null;
    burst = [];
  }

  function makeBolt(time, ambient) {
    const points = [[width * between(.94, .99), -10]];
    const tip = ambient ? .78 : .67;
    for (let i = 1; i <= 10; i += 1) {
      const p = i / 10;
      points.push([width * (1 - (1 - tip) * p) + between(-16, 16), height * p * .8]);
    }
    const forks = [2, 5, 7].map((i) => {
      const [x, y] = points[i];
      const direction = i === 5 ? 1 : -1;
      return [[x, y], [x + 18 * direction, y + 19], [x + 37 * direction, y + 28],
              [x + 49 * direction, y + 45]];
    });
    return { born: time, points, forks, strength: ambient ? .5 : .92 };
  }

  function trace(points) {
    ctx.beginPath();
    points.forEach(([x, y], index) => { if (index) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
    ctx.stroke();
  }

  function drawBolt(time) {
    if (!lightning) return;
    const elapsed = (time - lightning.born) / 800;
    if (elapsed >= 1) { lightning = null; return; }
    const intensity = (1 - elapsed) ** 1.6 * lightning.strength;
    ctx.save();
    ctx.globalCompositeOperation = 'screen';
    const cloud = ctx.createRadialGradient(width * .86, height * .31, 1,
                                          width * .86, height * .31, Math.min(width * .47, 300));
    cloud.addColorStop(0, 'rgba(79, 161, 255,' + intensity * .27 + ')');
    cloud.addColorStop(1, 'transparent');
    ctx.fillStyle = cloud;
    ctx.fillRect(0, 0, width, height);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.globalAlpha = intensity;
    ctx.shadowBlur = 15;
    ctx.shadowColor = '#70b4ff';
    ctx.strokeStyle = '#4c9bff';
    ctx.lineWidth = 4;
    trace(lightning.points);
    ctx.lineWidth = 1.6;
    ctx.strokeStyle = '#e3f5ff';
    trace(lightning.points);
    ctx.lineWidth = 1;
    lightning.forks.forEach(trace);
    ctx.restore();
  }

  function draw(time) {
    frame = 0;
    if (!ctx || !visible || document.hidden || level === 'off') return;
    const dt = lastFrame ? Math.min(.05, (time - lastFrame) / 1000) : 0;
    lastFrame = time;
    ctx.clearRect(0, 0, width, height);
    if (level === 'full' && time >= nextLightning) {
      lightning = makeBolt(time, true);
      nextLightning = time + between(7800, 14500);
    }
    if (level === 'full' && time >= nextSummon) {
      unleash(nextSpirit, true);
      nextSpirit = nextSpirit === 'fire' ? 'bolt' : 'fire';
      nextSummon = time + between(17000, 23000);
    }
    if (impact && time >= impact.at) {
      castImpact(impact, time);
      impact = null;
    }
    drawBolt(time);
    drawShockwave(time);

    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < particles.length; i += 1) {
      const p = particles[i];
      p.x += (p.vx + 8 * Math.sin(time / 750 + p.drift)) * dt;
      p.y += p.vy * dt;
      if (p.y < -8) { particles[i] = spark(true, p.cool); continue; }
      ctx.globalAlpha = p.alpha * (.75 + .25 * Math.sin(time / 280 + p.drift));
      ctx.fillStyle = p.cool ? '#8ac1fb' : '#e9a75a';
      ctx.fillRect(p.x, p.y, p.size, p.size * 1.7);
    }

    burst = burst.filter((p) => time < p.end);
    for (const p of burst) {
      ctx.globalAlpha = Math.min(1, (p.end - time) / 850);
      ctx.strokeStyle = p.cool ? '#9cd9ff' : '#ffba69';
      ctx.lineWidth = p.size;
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.vy += dt * 68;
      ctx.lineTo(p.x, p.y);
      ctx.stroke();
    }
    ctx.restore();
    frame = requestAnimationFrame(draw);
  }

  function sync() {
    if (!ctx || !visible || document.hidden || level === 'off') {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      lastFrame = 0;
      cancelSpell();
      if (ctx) ctx.clearRect(0, 0, width, height);
    } else if (!frame) {
      nextLightning = performance.now() + between(4600, 8500);
      nextSummon = performance.now() + 4200;
      frame = requestAnimationFrame(draw);
    }
  }

  function apply(levelName) {
    level = levelName;
    toggle.dataset.level = level;
    toggle.textContent = '特效 · ' + labels[level];
    toggle.setAttribute('aria-label', '特效' + labels[level] + '，点击切换强度');
    hero.dataset.effects = level;
    hero.querySelectorAll('[data-storm]').forEach((button) => { button.disabled = level === 'off' || !ctx; });
    cancelSpell();
    resize();
    sync();
  }

  function drawShockwave(time) {
    if (!shockwave) return;
    const progress = (time - shockwave.born) / 820;
    if (progress >= 1) { shockwave = null; return; }
    const radius = 12 + width * .48 * (1 - (1 - progress) ** 2);
    ctx.save();
    ctx.globalCompositeOperation = 'screen';
    ctx.strokeStyle = shockwave.cool ? '#a5d9ff' : '#ffbc67';
    ctx.lineWidth = 3 * (1 - progress);
    ctx.globalAlpha = .7 * (1 - progress);
    for (const ratio of [1, .66]) {
      ctx.beginPath();
      ctx.ellipse(shockwave.x, shockwave.y, radius * ratio, radius * .26 * ratio, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }

  function cancelSpell() {
    spellAnimations.forEach((animation) => animation.cancel());
    spellAnimations = [];
    impact = null;
    shockwave = null;
    burst = [];
    lightning = null;
  }

  function castImpact(effect, time) {
    const { cool, x, y } = effect;
    if (cool && level === 'full') lightning = makeBolt(time, false);
    shockwave = { born: time, x, y, cool };
    const count = level === 'low' ? 22 : 64;
    burst = Array.from({ length: count }, () => ({
      x: x + between(-26, 26), y: y + between(-20, 20), size: between(.8, 2.5),
      vx: between(-245, 245), vy: between(-190, 75), end: time + between(480, 1330), cool
    }));
    if (cool && level === 'full') {
      spellAnimations.push(claws.animate([
        { opacity: 0, transform: 'scale(.65)' },
        { opacity: 1, transform: 'scale(1)', offset: .16 },
        { opacity: 0, transform: 'scale(1.12)' }
      ], { duration: 670, easing: 'ease-out' }));
    }
  }

  function unleash(kind, ambient = false) {
    const time = performance.now();
    if (!ctx || !visible || level === 'off' || time - lastBurst < 900) return;
    lastBurst = time;
    cancelSpell();
    const cool = kind === 'bolt';
    const low = level === 'low';
    // Only use rigid translations, rotation and perspective scale on each sprite.
    const steps = cool ? [
      { opacity: 0, transform: 'translate(98%,-24%) scale(.68)' },
      { opacity: 1, transform: 'translate(31%,-20%) scale(.87)', offset: .25 },
      { opacity: 1, transform: 'translate(-22%,0%) scale(1.02)', offset: .52 },
      { opacity: .92, transform: 'translate(-52%,12%) scale(1.05)', offset: .69 },
      { opacity: 0, transform: 'translate(-99%,26%) scale(1.1)' }
    ] : [
      { opacity: 0, transform: 'translate(-95%,36%) rotate(-14deg) scale(.65)' },
      { opacity: 1, transform: 'translate(-24%,9%) rotate(-6deg) scale(.88)', offset: .24 },
      { opacity: 1, transform: 'translate(22%,-18%) rotate(-9deg) scale(.97)', offset: .49 },
      { opacity: .91, transform: 'translate(55%,-21%) rotate(-1deg) scale(1.06)', offset: .69 },
      { opacity: 0, transform: 'translate(120%,-43%) rotate(-9deg) scale(.98)' }
    ];
    const duration = low ? 1300 : cool ? 1750 : 2150;
    spellAnimations.push(spirits[kind].animate(steps, { duration, easing: 'cubic-bezier(.19,.67,.54,1)' }));
    if (!ambient) {
      caption.textContent = cool ? '白虎 · 奔雷袭' : '金龙 · 腾焰斩';
      caption.dataset.spell = kind;
      spellAnimations.push(caption.animate([
        { opacity: 0, transform: 'translateY(9px)' },
        { opacity: 1, transform: 'translateY(0)', offset: .21 },
        { opacity: 1, transform: 'translateY(0)', offset: .73 },
        { opacity: 0, transform: 'translateY(-4px)' }
      ], { duration, easing: 'ease-out' }));
    }
    impact = { at: time + duration * .35, x: width * (cool ? .38 : .63), y: height * .7, cool };
    nextLightning = Math.max(nextLightning, time + 5400);
    nextSummon = Math.max(nextSummon, time + 11000);
  }

  toggle.addEventListener('click', () => {
    const next = levels[(levels.indexOf(level) + 1) % levels.length];
    apply(next);
    try { localStorage.setItem(storageKey, next); } catch (error) {}
  });
  hero.addEventListener('click', (event) => {
    const target = event.target.closest('[data-storm]');
    if (target) unleash(target.dataset.storm);
  });
  document.addEventListener('storm:action', (event) => { unleash(event.detail === 'cast' ? 'bolt' : 'fire'); });
  document.addEventListener('visibilitychange', sync);
  if (typeof ResizeObserver === 'function') new ResizeObserver(resize).observe(hero);
  else window.addEventListener('resize', resize);
  if (typeof IntersectionObserver === 'function') {
    new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (visible) resize();
      sync();
    }).observe(hero);
  } else {
    visible = true;
  }
  if (media.addEventListener) media.addEventListener('change', (event) => { if (event.matches) apply('off'); });
  apply(level);
})();
