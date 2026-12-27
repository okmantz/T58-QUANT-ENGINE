/* Resources library and the email-alert walkthrough. */
(function (T) {
  'use strict';
  const PAGES = 'https://okmantz.github.io/T58-TRADE-ENGINE/';
  const RESOURCES = [
    ['DTR Method', [
      ['DTR Complete Trading Guide', 'resources/DTR-Complete-Trading-Guide.pdf', 'Full textbook v3.0 · 100 pages'],
      ['DTR Student Handbook', 'resources/DTR-Student-Handbook.pdf', 'Short version v1.0 · 28 pages']]],
    ['Playbooks', [
      ['MS-LSD Strategy Playbook', 'resources/MS-LSD-Strategy-Playbook.pdf', 'Market structure, liquidity, supply & demand · 11 pages'],
      ['M15 Pro Trend Intraday Playbook', 'resources/M15-Pro-Trend-Intraday-Playbook.pdf', 'Your intraday model · 5 pages']]],
    ['TradingView scripts', [
      ['SMC Structure Suite', 'tradingview/t58_smc_suite.pine', 'Indicator with BOS / CHoCH and sweep alerts'],
      ['Classic ORB Alerts', 'tradingview/t58_orb_alerts.pine', 'Opening range breakout with entry, SL, TP'],
      ['T58 Trade Levels', 'tradingview/t58_levels_alerts.pine', 'Push at your entry, stop and target, phone locked'],
      ['T58 Watchlist', 'tradingview/t58_watchlist_alerts.pine', 'Every tracked setup in one TradingView alert']]]];
  /* the Android app has no PDF viewer, so it opens the published copy in the browser */
  const link = (path) => (location.protocol === 'file:' ? PAGES : '') + path;

  function resourcesView() {
    return '<h1>Resources</h1><div class="card"><h2>Knowledge base</h2><input id="kb-q" type="search" placeholder="Search 2,900 entries: sweep, MES tick, CPI…"><div id="kb-out"></div></div><div class="card"><h2>Practice</h2><div class="res"><i>APP</i><div><b>Learn to Trade</b><small>Practise trading with no money on the line</small></div><span class="row"><a class="btn sm" href="https://okmantz.github.io/LEARN-TO-TRADE/" target="_blank" rel="noopener">Open</a></span></div></div>' + RESOURCES.map(([group, items]) => `<div class="card"><h2>${group}</h2>${items.map(([name, path, note]) =>
      `<div class="res"><i>${path.endsWith('.pdf') ? 'PDF' : 'PINE'}</i><div><b>${name}</b><small>${note}</small></div>
      <span class="row">${path.endsWith('.pdf') ? `<a class="btn sm" href="${link(path)}" target="_blank" rel="noopener">Open</a>` :
        `<button class="sm" data-act="copy-file" data-v="${path}">Copy</button>`}</span></div>`).join('')}</div>`).join('');
  }

  const SCRIPT = `/* T58 email relay. Runs in YOUR Google account and only ever emails YOU.
   The easy way: in the T58 app open Alerts -> Email alerts -> Copy my script (token already filled in). */
const TOKEN = 'change-this-to-a-long-random-phrase';

/* Press Run once: Google asks permission, then you get a test email. */
function test() {
  MailApp.sendEmail(Session.getEffectiveUser().getEmail(), 'T58: script is working', 'Now click Deploy -> New deployment -> Web app.');
}

function doPost(e) {
  const reply = (o) => ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
  try {
    const m = JSON.parse(e.postData.contents);
    if (m.token !== TOKEN || TOKEN.indexOf('change-this') === 0) return reply({ ok: false, error: 'Wrong or unchanged token' });
    MailApp.sendEmail(Session.getEffectiveUser().getEmail(), String(m.subject).slice(0, 150), String(m.body).slice(0, 2000));
    return reply({ ok: true });
  } catch (err) {
    return reply({ ok: false, error: 'Send failed' });
  }
}
`;
  const code = (token) => SCRIPT.replace("'change-this-to-a-long-random-phrase'", "'" + token + "'");
  const newToken = () => Array.from(crypto.getRandomValues(new Uint8Array(18)), (n) => n.toString(16).padStart(2, '0')).join('');

  const step = (n, title, body) => `<li><i>${n}</i><div><b>${title}</b><p>${body}</p></div></li>`;

  function emailCard(d, esc) {
    const e = d.email, ready = e.on && e.url;
    return `<div class="card feature"><h2>Email alerts from T58 ${ready ? '<span class="badge ok">On</span>' : ''}</h2>
      <p class="mute">Free. About 5 minutes, once. A computer is easiest. Use a personal @gmail.com account. Emails go to that same account.</p>
      <ol class="steps">
      ${step(1, 'Copy your script', 'Tap the button. Your private password is already inside it.<button class="primary wide" data-act="copy-script">Copy my script</button>')}
      ${step(2, 'Paste it into Google', 'Open the page below. Click inside the code box, select all (Ctrl+A or ⌘A), paste, then click the save (disk) icon.<a class="btn wide" href="https://script.google.com/home/projects/create" target="_blank" rel="noopener">Open a new Google script</a>')}
      ${step(3, 'Press Run and allow it', 'Click <em>Run</em> at the top. Google asks for permission: pick your account. If it says “Google hasn’t verified this app”, click <em>Advanced</em>, then <em>Go to … (unsafe)</em>, then <em>Allow</em>. It is your own script. A test email should arrive.')}
      ${step(4, 'Deploy it', 'Click <em>Deploy</em> → <em>New deployment</em>. Click the gear → <em>Web app</em>. Set <em>Execute as: Me</em> and <em>Who has access: Anyone</em>. Click <em>Deploy</em>, then copy the <em>Web app URL</em> (it ends in /exec).')}
      ${step(5, 'Paste the URL here and test', `<label>Web app URL<input type="url" data-email="url" value="${esc(e.url)}" placeholder="https://script.google.com/macros/s/…/exec"></label>
        <button class="primary wide" data-act="mail-test">Send test email</button>`)}
      </ol>
      <label class="switch">Email every alert<input type="checkbox" data-email="on" ${e.on ? 'checked' : ''}></label>
      <details><summary>No email arrived?</summary><ul class="help"><li>Check spam.</li><li>URL must end in <b>/exec</b>, not /dev.</li><li>“Who has access” must be <b>Anyone</b>.</li>
        <li>“Wrong token”: repeat step 1, paste again, save, then Deploy → Manage deployments → pencil → Version: New version → Deploy.</li><li>Google allows only a limited number of emails a day.</li></ul></details>
      <p class="mute" style="margin-top:10px">These emails are sent only while T58 is watching your chart (Android auto watch, computer live watch, or a scan you run). For alerts with your phone off, use TradingView below.</p></div>
    <div class="card"><h2>Email alerts with your phone locked (TradingView)</h2>
      <ol class="steps">
      ${step(1, 'Copy a script', '<span class="grid"><button data-act="copy-file" data-v="tradingview/t58_smc_suite.pine">SMC alerts</button><button data-act="copy-file" data-v="tradingview/t58_orb_alerts.pine">ORB alerts</button></span>')}
      ${step(2, 'Add it to your chart', 'On tradingview.com open the <em>Pine Editor</em>, delete what is there, paste, click <em>Add to chart</em>.')}
      ${step(3, 'Create the alert', 'Click the <em>Alert</em> clock. Condition: the T58 script → <em>Any alert() function call</em>.')}
      ${step(4, 'Turn on email', 'Open the <em>Notifications</em> tab, tick <em>Send email</em> (and <em>Notify in app</em>), click <em>Create</em>. Done.')}
      </ol>
      <p class="mute">TradingView’s free plan allows price alerts only; script alerts need a paid plan.</p>
      <p class="mute" style="margin-top:8px"><b>DTR, free option:</b> after your M30 scan, create a TradingView price alert at each saved midpoint with <em>Send email</em> ticked. When it fires, scan M3.</p></div>`;
  }
  T.guide = { RESOURCES, resourcesView, emailCard, code, newToken, step };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
