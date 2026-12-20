// Makes the pictures in the README:  node docs/demo/make.mjs [WORK_FOLDER]
// Needs Google Chrome, Docker and the tests' image (see CONTRIBUTING.md). No TV.
//
// The card on the TV, its QR code and the phone page are the real ones, run by the real
// clip server. The match, the TV, the remote, the share sheet and the chat are drawn.
import { spawn, execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync, rmSync, existsSync, copyFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url)), REPO = resolve(HERE, '../..'), OUT = join(REPO, 'docs/media');
const WORK = resolve(process.argv[2] || mkdtempSync(join(tmpdir(), 'couchclip-demo-')));
const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const IMAGE = 'couchclip-hosttest', BOX = 'couchclip-demo', DEBUG = 9333, FPS = 30;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const docker = (...a) => execFileSync('docker', a, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] });
const ffmpeg = (...a) => docker('run', '--rm', '-v', WORK + ':/demo', '-w', '/demo', IMAGE, 'ffmpeg', '-v', 'error', '-y', ...a);
mkdirSync(OUT, { recursive: true });
mkdirSync(WORK, { recursive: true });

const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=' + DEBUG, '--user-data-dir=' + join(WORK, 'chrome'),
  '--no-first-run', '--hide-scrollbars', '--autoplay-policy=no-user-gesture-required', '--ignore-certificate-errors',
  // The stage looks into the card's frame.
  '--disable-web-security', '--allow-file-access-from-files', 'about:blank'], { stdio: 'ignore' });

async function tab(width, height, scale = 1, mobile = false) {
  const url = `http://127.0.0.1:${DEBUG}/json/new?about:blank`;
  let info;
  for (let i = 0; i < 50 && !info; i++) info = await fetch(url, { method: 'PUT' }).then(r => r.json(), () => sleep(200));
  const ws = new WebSocket(info.webSocketDebuggerUrl);
  await new Promise(r => { ws.onopen = r; });
  let id = 0;
  const waiting = new Map(), t = { on: {} };
  ws.onmessage = m => {
    const j = JSON.parse(m.data);
    if (j.id) { const [ok, no] = waiting.get(j.id); waiting.delete(j.id); j.error ? no(new Error(j.error.message)) : ok(j.result); }
    else t.on[j.method]?.(j.params, j.sessionId);
  };
  t.send = (method, params = {}, sessionId) => new Promise((ok, no) => { waiting.set(++id, [ok, no]); ws.send(JSON.stringify({ id, method, params, sessionId })); });
  t.run = async (expression, session) => {
    const r = await t.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }, session);
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  };
  t.go = async (to, ms = 800) => { await t.send('Page.navigate', { url: to }); await sleep(ms); };
  // The same inside the phone page: its frame has a process of its own.
  t.inPhone = expression => t.phone ? t.run(expression, t.phone) : Promise.reject(new Error('no phone page'));
  t.until = async (expression, run = t.run, ms = 15000) => {
    for (const end = Date.now() + ms; Date.now() < end; await sleep(80)) if (await run(expression).catch(() => false)) return;
    writeFileSync(join(WORK, 'failed.png'), Buffer.from((await t.send('Page.captureScreenshot', { format: 'png' })).data, 'base64'));
    throw new Error('never came true: ' + expression + '\nnow: ' + await run(expression).catch(e => e.message) + '\nin ' + await run('location.href + " " + document.body.innerText.slice(0, 300)').catch(e => e.message) + '\nsee ' + join(WORK, 'failed.png'));
  };
  t.shot = async name => writeFileSync(join(OUT, name), Buffer.from((await t.send('Page.captureScreenshot', { format: 'png' })).data, 'base64'));
  await t.send('Page.enable');
  await t.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile });
  return t;
}
const look = (t, value) => t.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value }] });

async function match() {
  if (existsSync(join(WORK, 'match.mp4'))) return;
  const t = await tab(1280, 720);
  await t.send('Page.navigate', { url: pathToFileURL(join(HERE, 'stage.html')).href });
  await sleep(300);
  await t.run(`new Promise(r => { const s = document.createElement('script'); s.src = 'scene.js'; s.onload = r; document.head.append(s); })`);
  await t.run(`globalThis.k = Object.assign(document.createElement('canvas'), { width: 1280, height: 720 }); globalThis.x = k.getContext('2d'); 1`);
  const enc = spawn('docker', ['run', '--rm', '-i', '-v', WORK + ':/demo', IMAGE, 'ffmpeg', '-v', 'error', '-y', '-f', 'image2pipe', '-c:v', 'mjpeg',
    '-r', FPS, '-i', '-', '-f', 'lavfi', '-i', 'anoisesrc=r=48000:c=pink:a=0.1', '-shortest', '-c:v', 'libx264', '-crf', '20', '-g', '20', '-bf', '0',
    '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ac', '2', '-movflags', '+faststart', '/demo/match.mp4'].map(String), { stdio: ['pipe', 'inherit', 'inherit'] });
  for (let f = 0; f < 92 * FPS; f += 10) {
    const jpegs = await t.run(`Array.from({ length: 10 }, (_, i) => { drawScene(x, (${f} + i) / ${FPS}); return k.toDataURL('image/jpeg', .93).slice(23); })`);
    for (const j of jpegs) if (!enc.stdin.write(Buffer.from(j, 'base64'))) await new Promise(r => enc.stdin.once('drain', r));
  }
  enc.stdin.end();
  await new Promise(r => enc.on('close', r));
}

function serve() {
  try { docker('rm', '-f', BOX); } catch {}
  docker('run', '-d', '--rm', '--name', BOX, '-v', REPO + ':/work:ro', '-v', WORK + ':/demo:ro', '-e', 'PYTHONDONTWRITEBYTECODE=1',
    '-p', '127.0.0.1:8095:9095', '-p', '127.0.0.1:8096:8096', IMAGE, 'sh', '/work/docs/demo/serve.sh');
}
// The buffer as the recorder leaves it: the newest part was written just now.
const fresh = () => docker('exec', BOX, 'sh', '-c',
  'n=$(date +%s); for f in $(ls -r /tmp/couchclip/seg*.ts); do touch -d @$n $f; n=$((n - 2)); done');

async function demo() {
  const t = await tab(1200, 660);
  await look(t, 'light');
  // As on a phone: the page may open the share sheet. The stage draws one.
  t.on['Target.attachedToTarget'] = p => {
    if (p.targetInfo.type === 'iframe') {
      t.phone = p.sessionId;
      t.send('Page.enable', {}, t.phone);
      t.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] }, t.phone);
      t.send('Page.addScriptToEvaluateOnNewDocument', { source: `navigator.canShare = () => true;
        navigator.share = async () => { top.postMessage('share', '*'); };` }, t.phone);
    }
    t.send('Runtime.runIfWaitingForDebugger', {}, p.sessionId);
  };
  await t.send('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: true, flatten: true });
  await t.go(pathToFileURL(join(HERE, 'stage.html')).href);
  const url = name => JSON.stringify(pathToFileURL(join(WORK, name)).href);
  await t.run(`globalThis.$ = s => document.querySelector(s);
    globalThis.say = (n, s) => { $('#say b').textContent = n; $('#say span').textContent = s; };
    addEventListener('message', e => { if (e.data === 'share') document.body.classList.add('sheet'); });
    globalThis.at = (x, y) => Object.assign($('#finger').style, { left: x + 'px', top: y + 'px' });
    globalThis.tap = async (x, y, act) => { at(x, y); $('#finger').classList.add('on'); await new Promise(r => setTimeout(r, 350));
      $('#finger').classList.add('down'); await new Promise(r => setTimeout(r, 150)); act();
      $('#finger').classList.remove('down'); await new Promise(r => setTimeout(r, 250)); $('#finger').classList.remove('on'); };
    $('#match').src = ${url('match.mp4')}; $('#sent').src = ${url('match.mp4')};
    $('#match').currentTime = 64.9; $('#sent').currentTime = 66; say(1, 'Something great happens on TV'); 1`);
  await t.until(`$('#match').readyState > 3 && $('#sent').readyState > 1`);
  const tapPhone = async button => {
    const [x, y] = await t.inPhone(`(r => [r.left + r.width / 2, r.top + r.height / 2])(document.querySelector('${button}').getBoundingClientRect())`);
    const done = t.run(`(p => tap(p.left + ${x} * p.width / 375, p.top + ${y} * p.width / 375, () => {}))($('#page').getBoundingClientRect())`);
    await sleep(500);
    await t.inPhone(`document.querySelector('${button}').click()`);
    await done;
  };
  fresh();
  const frames = [];
  t.on['Page.screencastFrame'] = p => {
    frames.push({ at: p.metadata.timestamp, data: p.data });
    t.send('Page.screencastFrameAck', { sessionId: p.sessionId });
  };
  await t.send('Page.startScreencast', { format: 'png', everyNthFrame: 2 });
  await t.run(`$('#match').play()`);
  await sleep(4300);
  fresh();
  await t.run(`document.body.classList.add('pressed'); say(2, 'Press a button on the remote'); 1`);
  await sleep(250);
  await t.run(`$('#card').src = ${JSON.stringify(pathToFileURL(join(REPO, 'app/index.html')).href)}; $('#card').hidden = false; 1`);
  await t.until(`$('#card').contentDocument.body.classList.contains('scan')`);
  await sleep(1500);
  await t.run(`$('#scan').innerHTML = $('#card').contentDocument.querySelector('#code').outerHTML; document.body.classList.remove('nophone'); say(3, 'Scan the code'); 1`);
  await sleep(1700);
  // The card does not say when the clip is saved, so look for one that serve.sh did not make.
  let token;
  for (let i = 0; !token; i++) {
    token = JSON.parse(docker('exec', BOX, 'python3', '-c',
      'import json; d = json.load(open("/tmp/clips/.index.json")); print(json.dumps(next((k for k in d if "-old-" not in d[k]["file"]), None)))'));
    if (i > 50) throw new Error('the clip was not saved');
  }
  await t.run(`$('#page').src = 'https://127.0.0.1:8096/C/${token}'; 1`);
  await t.until(`$('share').textContent.startsWith('Share') && !$('share').hidden && $('video').readyState > 0`, t.inPhone);
  await t.run(`document.body.classList.add('page'); say(4, 'Pick how much to keep'); 1`);
  await t.inPhone(`$('video').muted = true; $('video').currentTime = 10.8; $('video').play()`);
  await sleep(1300);
  await tapPhone('#lengths button:nth-child(2)');
  await sleep(700);
  await tapPhone('#lengths button:nth-child(1)');
  await sleep(500);
  await t.run(`say(5, 'Share it with family and friends'); 1`);
  await tapPhone('#share');
  await t.until(`document.body.classList.contains('sheet')`);
  await sleep(900);
  await t.run(`(r => tap(r.left + 26, r.top + 26, () => { document.body.classList.remove('sheet'); document.body.classList.add('chat'); $('#sent').play(); }))($('#sheet u').getBoundingClientRect())`);
  await sleep(900);
  await t.run(`document.querySelectorAll('#chat p')[0].classList.add('on'); 1`);
  await sleep(900);
  await t.run(`document.querySelectorAll('#chat p')[1].classList.add('on'); 1`);
  await sleep(2200);
  await t.send('Page.stopScreencast');

  rmSync(join(WORK, 'frames'), { recursive: true, force: true });
  mkdirSync(join(WORK, 'frames'));
  let list = '';
  frames.forEach((f, i) => {
    writeFileSync(join(WORK, 'frames', i + '.png'), Buffer.from(f.data, 'base64'));
    const next = frames[i + 1]?.at ?? f.at + 0.1;
    list += `file 'frames/${i}.png'\nduration ${(next - f.at).toFixed(4)}\n`;
  });
  writeFileSync(join(WORK, 'frames.txt'), list);
  ffmpeg('-f', 'concat', '-safe', '0', '-i', 'frames.txt', '-vf', 'fps=30,format=yuv420p', '-c:v', 'libx264', '-crf', '20', '-movflags', '+faststart', 'demo.mp4');
  // WebP: a third of the size of a GIF, and GitHub shows it the same way.
  ffmpeg('-i', 'demo.mp4', '-vf', 'fps=10,scale=900:-2:flags=lanczos', '-c:v', 'libwebp_anim', '-q:v', '50', '-compression_level', '4', '-loop', '0', 'demo.webp');
  copyFileSync(join(WORK, 'demo.webp'), join(OUT, 'demo.webp'));
  console.log(frames.length, 'frames,', (frames.at(-1).at - frames[0].at).toFixed(1), 's');
  return token;
}

async function still(token) {
  const t = await tab(390, 800, 2, true);
  await look(t, 'light');
  await t.send('Page.addScriptToEvaluateOnNewDocument', { source: 'navigator.canShare = () => true;' });
  await t.go('https://127.0.0.1:8096/C/' + token, 1500);
  await t.run(`document.querySelector('video').currentTime = 12.5; 1`);
  await sleep(700);
  await t.shot('phone.png');
}

try {
  await match();
  serve();
  for (let i = 0; ; i++) {
    await sleep(500);
    if (await fetch('http://127.0.0.1:8095/').then(r => r.status === 404, () => false)) break;
    if (i > 60) throw new Error('the clip server did not start');
  }
  await sleep(2500);  // its certificate
  await still(await demo());
} finally {
  chrome.kill();
  try { docker('rm', '-f', BOX); } catch {}
}
console.log('in', OUT, 'and', WORK);
