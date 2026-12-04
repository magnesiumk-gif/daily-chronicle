const http = require('http');
const fs = require('fs');

const PORT = process.argv[2] || '9223';
const URL_WANT = process.argv[3] || 'github.io';
const OUT = process.argv[4] || '_live.png';
const CAT = process.argv[5] || '';

function getJson(url) {
  return new Promise((resolve, reject) => {
    http.get(url, (res) => {
      let d = '';
      res.on('data', (c) => (d += c));
      res.on('end', () => { try { resolve(JSON.parse(d)); } catch (e) { reject(e); } });
    }).on('error', reject);
  });
}

(async () => {
  const tabs = await getJson(`http://127.0.0.1:${PORT}/json`);
  const page = tabs.find((t) => t.type === 'page' && new RegExp(URL_WANT).test(t.url));
  if (!page) { console.log('no tab matching', URL_WANT, tabs.map(t => t.url).join(' | ')); process.exit(1); }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  const send = (m, p) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method: m, params: p })); });
  ws.addEventListener('message', (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg.result); pending.delete(msg.id); }
  });
  await new Promise((r) => ws.addEventListener('open', r));

  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
    if (r.exceptionDetails) return { ERR: r.exceptionDetails.text };
    return r.result.value;
  };

  await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 1400, deviceScaleFactor: 1, mobile: false });
  await new Promise((r) => setTimeout(r, 2500));

  console.log('url:', await ev('location.href'));
  console.log('title:', await ev('document.title'));

  if (CAT) {
    await ev(`document.querySelector('#nav button[data-cat="${CAT}"]').click()`);
    await new Promise((r) => setTimeout(r, 900));
    console.log('section:', await ev(`document.getElementById('desk-title').textContent + ' | ' + document.getElementById('desk-count').textContent`));
  }

  const shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(OUT, Buffer.from(shot.data, 'base64'));
  console.log('saved', OUT, fs.statSync(OUT).size);
  ws.close();
  process.exit(0);
})();
