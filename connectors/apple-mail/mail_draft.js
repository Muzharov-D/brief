// Черновики ответов в Почте macOS. Ничего не отправляет: письмо сохраняется в «Черновики» ящика
// (Exchange синхронизирует их в Outlook и на телефон), отправляет владелец сам.
// Использование: osascript -l JavaScript mail_draft.js <вход.json>
// Вход: {"items":[{"account":"Exchange","to":["a@b.ru"],"cc":[],"subject":"Re: …","body":"…"}]}
// Пропускает, если в черновиках ящика уже есть письмо с той же темой. Не больше MAX за запуск.
ObjC.import('Foundation');
const MAX = 5;
const DRAFTS = /^(drafts|черновики)$/i;

function run(argv) {
  const raw = $.NSString.stringWithContentsOfFileEncodingError(argv[0], $.NSUTF8StringEncoding, null);
  if (!raw || raw.isNil()) return JSON.stringify({ error: 'Не прочитан вход: ' + argv[0] });
  const items = (JSON.parse(ObjC.unwrap(raw)).items || []).slice(0, MAX);
  const Mail = Application('Mail');
  const saved = [], skipped = [];
  items.forEach(it => {
    const subject = (it.subject || '').trim(), body = (it.body || '').trim();
    const to = (it.to || []).filter(Boolean);
    if (!subject || !body || !to.length) { skipped.push({ subject, why: 'нет темы, текста или адресата' }); return; }
    let acc;
    try { acc = it.account ? Mail.accounts.byName(it.account) : Mail.accounts()[0]; acc.name(); }
    catch (e) { skipped.push({ subject, why: 'нет ящика ' + (it.account || '') }); return; }
    const box = acc.mailboxes().find(b => DRAFTS.test(b.name()));
    if (!box) { skipped.push({ subject, why: 'в ящике нет папки черновиков' }); return; }
    if (box.messages.whose({ subject: subject })().length) { skipped.push({ subject, why: 'черновик с этой темой уже есть' }); return; }
    const msg = Mail.OutgoingMessage({ subject, content: body, visible: false, sender: acc.emailAddresses()[0] });
    Mail.outgoingMessages.push(msg);
    to.forEach(a => msg.toRecipients.push(Mail.Recipient({ address: a })));
    (it.cc || []).filter(Boolean).forEach(a => msg.ccRecipients.push(Mail.Recipient({ address: a })));
    try {
      msg.save();
      saved.push({ account: acc.name(), subject });
    } catch (e) {
      skipped.push({ subject, why: 'не сохранилось: ' + e.message });
    }
    try { Mail.delete(msg); } catch (e) {} // убрать скрытое окно письма; сохранённый черновик остаётся
    // Exchange сохраняет черновик уже в момент создания письма, ещё без адресатов, и второй раз при save:
    // в «Черновиках» оказывались две копии. Пустую копию создали мы сами (выше проверено, что черновика
    // с этой темой не было), поэтому убираем её; черновик с адресатами остаётся.
    if (saved.length && saved[saved.length - 1].subject === subject) {
      for (let i = 0; i < 15; i++) {  // вторая копия появляется в ящике не сразу: ждём её до 15 секунд
        delay(1);
        const copies = box.messages.whose({ subject: subject })();
        const empty = copies.filter(m => { try { return m.toRecipients().length === 0; } catch (e) { return false; } });
        if (copies.length > empty.length && empty.length) { empty.forEach(m => { try { Mail.delete(m); } catch (e) {} }); break; }
      }
    }
  });
  return JSON.stringify({ drafts_saved: saved, skipped }, null, 2);
}
