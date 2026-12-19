/* T58 email relay. Runs in YOUR Google account and only ever emails YOU.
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
