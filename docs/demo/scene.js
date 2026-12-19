// A made-up football match for the demo, so that it shows nobody's film or broadcast.
// drawScene(canvas context, seconds) paints one 1280x720 frame.
const SHOTS = [
  { t: 7, to: [470, 330], keeper: -1, out: 'save' },
  { t: 21, to: [700, 60], keeper: 1, out: 'over' },
  { t: 36, to: [800, 320], keeper: 1, out: 'save' },
  { t: 51, to: [330, 120], keeper: -1, out: 'wide' },
  { t: 66.4, to: [838, 208], keeper: -1, out: 'goal' },
];
const noise = n => { const x = Math.sin(n * 127.1) * 43758.5453; return x - Math.floor(x); };
const ease = x => { x = Math.max(0, Math.min(1, x)); return x * x * (3 - 2 * x); };
const mix = (a, b, x) => a + (b - a) * x;

function person(c, x, y, s, shirt, shorts, o = {}) {
  c.save();
  c.translate(x, y);
  c.rotate(o.lean || 0);
  c.scale(s, s);
  c.lineCap = 'round';
  const limb = (x1, y1, x2, y2, w, col) => { c.strokeStyle = col; c.lineWidth = w; c.beginPath(); c.moveTo(x1, y1); c.lineTo(x2, y2); c.stroke(); };
  const step = o.step || 0, arms = o.arms || 0;
  limb(-8, -50, -10 - step * 16, -6, 12, '#e8b48c');
  limb(8, -50, 10 + step * 16, -6, 12, '#e8b48c');
  limb(-10 - step * 16, -10, -10 - step * 18, 0, 13, '#22252a');
  limb(10 + step * 16, -10, 10 + step * 18, 0, 13, '#22252a');
  limb(-20, -96, -34 - arms * 8, -66 - arms * 72, 11, shirt);
  limb(20, -96, 34 + arms * 8, -66 - arms * 72, 11, shirt);
  c.fillStyle = shorts;
  c.beginPath(); c.roundRect(-19, -62, 38, 26, 6); c.fill();
  c.fillStyle = shirt;
  c.beginPath(); c.roundRect(-23, -108, 46, 54, 12); c.fill();
  if (o.number) { c.fillStyle = '#fff'; c.font = '700 26px sans-serif'; c.textAlign = 'center'; c.fillText(o.number, 0, -73); }
  c.fillStyle = '#e8b48c';
  c.beginPath(); c.arc(0, -124, 15, 0, 7); c.fill();
  c.fillStyle = o.hair || '#3a2a20';
  c.beginPath(); c.arc(0, -127, 15, Math.PI, 0); c.fill();
  c.restore();
}

function drawScene(c, t) {
  const shot = SHOTS.filter(s => t >= s.t - 6).pop() || SHOTS[0];
  const d = t - shot.t, goal = shot.out === 'goal' && d > 0.75;
  // Stand
  c.fillStyle = '#1d2233'; c.fillRect(0, 0, 1280, 300);
  for (let i = 0; i < 900; i++) {
    const row = Math.floor(i / 75), x = (i % 75) * 17.4 + (row % 2) * 8;
    const jump = goal ? Math.abs(Math.sin(t * 9 + noise(i) * 6)) * 11 : Math.sin(t * 2 + noise(i) * 6) * 1.2;
    c.fillStyle = ['#c9403a', '#d9d4c8', '#8c2f2b', '#3e4a6b', '#e0a83c', '#6b7390'][Math.floor(noise(i + 9) * 6)];
    c.beginPath(); c.arc(x, 14 + row * 20 - jump, 7, 0, 7); c.fill();
  }
  c.fillStyle = 'rgba(10,12,24,.35)'; c.fillRect(0, 0, 1280, 300);
  // Boards
  c.fillStyle = '#f2efe8'; c.fillRect(0, 252, 1280, 48);
  c.fillStyle = '#1b1d20'; c.font = '700 26px sans-serif'; c.textAlign = 'left';
  for (let i = -1; i < 5; i++) c.fillText(['SUNDAY LEAGUE', 'MADE-UP FC'][Math.abs(i) % 2], i * 330 + (t * 24) % 660 - 200, 285);
  // Grass
  for (let i = 0; i < 9; i++) {
    const y = 300 + 420 * (i / 9) ** 1.5, y2 = 300 + 420 * ((i + 1) / 9) ** 1.5;
    c.fillStyle = i % 2 ? '#3c8f47' : '#358340'; c.fillRect(0, y, 1280, y2 - y + 1);
  }
  c.strokeStyle = 'rgba(255,255,255,.85)'; c.lineWidth = 5;
  c.beginPath(); c.moveTo(0, 384); c.lineTo(1280, 384); c.stroke();
  c.beginPath(); c.moveTo(250, 384); c.lineTo(150, 500); c.lineTo(1130, 500); c.lineTo(1030, 384); c.stroke();
  // Net
  const [gx, gy, gw, gh] = [390, 170, 500, 214], hit = goal ? Math.exp(-(d - 0.75) * 2.2) * Math.sin((d - 0.75) * 16) : 0;
  c.strokeStyle = 'rgba(255,255,255,.38)'; c.lineWidth = 1.6;
  const bulge = (x, y) => { const r = Math.hypot(x - shot.to[0], y - shot.to[1]); return hit * 26 * Math.exp(-r * r / 9000); };
  for (let i = 0; i <= 25; i++) { c.beginPath(); for (let j = 0; j <= 20; j++) { const x = gx + gw * i / 25, y = gy + gh * j / 20; c.lineTo(x + bulge(x, y), y - bulge(x, y)); } c.stroke(); }
  for (let j = 0; j <= 11; j++) { c.beginPath(); for (let i = 0; i <= 50; i++) { const x = gx + gw * i / 50, y = gy + gh * j / 11; c.lineTo(x + bulge(x, y), y - bulge(x, y)); } c.stroke(); }
  c.strokeStyle = '#fff'; c.lineWidth = 10; c.lineJoin = 'round';
  c.beginPath(); c.moveTo(gx, gy + gh); c.lineTo(gx, gy); c.lineTo(gx + gw, gy); c.lineTo(gx + gw, gy + gh); c.stroke();
  // Goalkeeper
  const dive = ease((d - 0.25) / 0.5) * (d > 4 ? 1 - ease((d - 4) / 1) : 1);
  person(c, 640 + shot.keeper * 150 * dive + Math.sin(t * 2.2) * 14 * (1 - dive), 386 - Math.sin(dive * Math.PI) * 34 - dive * 12, 0.82,
    '#e0a83c', '#22252a', { lean: shot.keeper * 1.15 * dive, arms: 0.25 + dive * 0.75, step: 0.3 });
  // Ball
  const fly = ease(d / 0.8), end = shot.out === 'save' ? [640 + shot.keeper * 260, 300] : shot.to;
  let bx = 620, by = 612, br = 17;
  if (d >= 0 && d < 5) {
    const curve = Math.sin(fly * Math.PI) * (shot.to[0] > 640 ? 90 : -90);
    bx = mix(620, end[0], fly) + curve; by = mix(612, end[1], fly) - Math.sin(fly * Math.PI) * 60; br = mix(17, 10, fly);
    if (d > 0.8) { const f = Math.min(1, (d - 0.8) / 0.7); by = mix(end[1], 378, f * f); if (shot.out === 'over' || shot.out === 'wide') br = 0; }
  }
  if (br) {
    c.fillStyle = 'rgba(0,0,0,.25)'; c.beginPath(); c.ellipse(bx, mix(628, 388, d > 0 ? fly : 0), br, br * 0.3, 0, 0, 7); c.fill();
    c.fillStyle = '#fff'; c.beginPath(); c.arc(bx, by, br, 0, 7); c.fill();
    c.fillStyle = '#22252a'; const a = d > 0 ? d * 14 : 0;
    for (let i = 0; i < 3; i++) { c.beginPath(); c.arc(bx + Math.cos(a + i * 2.1) * br * 0.55, by + Math.sin(a + i * 2.1) * br * 0.55, br * 0.24, 0, 7); c.fill(); }
  }
  // Striker, seen from behind
  const run = ease((d + 1.5) / 1.5), party = goal ? ease((d - 1.1) / 0.5) : 0;
  person(c, mix(500, 585, run) - party * 110, mix(706, 648, run) + party * 30 - (party ? Math.abs(Math.sin(d * 6)) * 38 : 0), mix(1.5, 1.36, run),
    '#c9403a', '#f2efe8', { number: '9', arms: party, step: d > -1.5 && d < 0.1 ? Math.sin(t * 15) : 0.25 });
  // Confetti
  if (goal) for (let i = 0; i < 130; i++) {
    const a = d - 0.9 - noise(i) * 0.8;
    if (a < 0) continue;
    c.fillStyle = ['#c9403a', '#ffb454', '#f2efe8'][i % 3];
    c.save(); c.translate(noise(i + 50) * 1280 + Math.sin(a * 3 + i) * 18, -20 + a * (150 + noise(i + 99) * 130)); c.rotate(a * 5 + i); c.fillRect(-6, -3, 12, 6); c.restore();
  }
  // Scoreboard, top left: the card comes up top right
  const s = Math.floor(89 * 60 - 40 + t), box = (x, w, col) => { c.fillStyle = col; c.beginPath(); c.roundRect(x, 36, w, 46, 8); c.fill(); };
  c.font = '700 25px sans-serif'; c.textAlign = 'center';
  box(40, 92, '#c9403a'); box(136, 92, '#15171a'); box(232, 92, '#31538f'); box(328, 100, '#f2efe8');
  c.fillStyle = '#fff'; c.fillText('RED', 86, 68); c.fillText(goal ? '2 - 1' : '1 - 1', 182, 68); c.fillText('BLU', 278, 68);
  c.fillStyle = '#15171a'; c.fillText(Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'), 378, 68);
  if (goal) {
    const a = ease((d - 1) / 0.25) * (1 - ease((d - 12) / 0.6));
    c.globalAlpha = a; c.fillStyle = '#c9403a'; c.fillRect(0, 520, 1280, 104);
    c.fillStyle = '#fff'; c.font = '800 78px sans-serif'; c.fillText('GOAL!', 640, 600); c.globalAlpha = 1;
  }
}
if (typeof module !== 'undefined') module.exports = { drawScene };
