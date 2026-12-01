// Письма из Почты macOS (входящие всех ящиков, в том числе Exchange). Только чтение:
// письма не открываются в интерфейсе и не помечаются прочитанными.
// Использование: osascript -l JavaScript mail.js [часов_назад=16] [символов_текста=500] [inbox|sent] [фильтр]
// фильтр: регулярное выражение по отправителю и теме (без учёта регистра); с ним скрипт быстрее,
// потому что текст писем, не подошедших под фильтр, не читается.
// Вывод: JSON-массив писем, новые сверху.
function localIso(d) {
  const p = n => String(n).padStart(2, '0');
  const off = -d.getTimezoneOffset();
  const sign = off >= 0 ? '+' : '-';
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}` +
    `${sign}${p(Math.floor(Math.abs(off) / 60))}:${p(Math.abs(off) % 60)}`;
}

// Третий аргумент `sent` читает отправленные вместо входящих.
function run(argv) {
  const hoursBack = Number(argv[0] || 16);
  const bodyChars = argv[1] === undefined || argv[1] === '' ? 500 : Number(argv[1]);
  const folder = argv[2] === 'sent' ? /^(sent|sent messages|sent items|отправленные)$/i : /^(inbox|входящие)$/i;
  const since = new Date(Date.now() - hoursBack * 3600 * 1000);
  const filter = argv[3] ? new RegExp(argv[3], 'i') : null;
  const Mail = Application('Mail');
  const out = [];
  let gone = 0;
  Mail.accounts().forEach(acc => {
    let boxes = [], accName = '';
    try {
      accName = acc.name();
      boxes = acc.mailboxes().filter(b => folder.test(b.name()));
    } catch (e) { console.log(`ящик пропущен: ${accName || '?'}: ${e}`); return; }
    boxes.forEach(box => {
      let msgs = [];
      const dateField = argv[2] === 'sent' ? 'dateSent' : 'dateReceived';
      let spec = null;
      try { spec = box.messages.whose({ [dateField]: { _greaterThan: since } }); msgs = spec(); } catch (e) { console.log(`папка пропущена: ${accName}: ${e}`); return; }
      // С фильтром отправителей и темы всей папки берём одним запросом к Почте, а не по письму: на двух неделях
      // входящих это секунды вместо минут. Если папка изменилась между запросами (длины разные), фильтруем по письму.
      if (filter && msgs.length) {
        try {
          const senders = spec.sender(), subjects = spec.subject();
          if (senders.length === msgs.length && subjects.length === msgs.length) {
            msgs = msgs.filter((m, i) => filter.test(senders[i] + ' ' + subjects[i]));
          }
        } catch (e) {}
      }
      msgs.forEach(m => {
        // Почта синхронизирует ящик, пока мы читаем: письмо, найденное поиском, может уже уйти в другую папку
        // или удалиться («Не удается получить объект», -1728). Такое письмо пропускаем, остальные читаем.
        try {
          if (filter) {
            let head = '';
            try { head = m.sender() + ' ' + m.subject(); } catch (e) {}
            if (!filter.test(head)) return;
          }
          let body = '';
          // без текста (символов=0) письмо не открывается целиком: так быстрее, когда нужны только отправитель и тема
          if (bodyChars > 0) { try { body = (m.content() || '').replace(/\s+/g, ' ').trim().slice(0, bodyChars); } catch (e) {} }
          let to = [], cc = [];
          try { to = m.toRecipients().map(r => r.address()); } catch (e) {}
          try { cc = m.ccRecipients().map(r => r.address()); } catch (e) {}
          out.push({
            account: accName,
            received: localIso(argv[2] === 'sent' ? m.dateSent() : m.dateReceived()),
            from: m.sender(),
            to, cc,
            subject: m.subject(),
            read: m.readStatus(),
            flagged: m.flaggedStatus(),
            replied: m.wasRepliedTo(),
            body,
          });
        } catch (e) { gone++; }
      });
    });
  });
  if (gone) console.log(`пропущено писем, исчезнувших во время чтения: ${gone}`);
  out.sort((a, b) => b.received.localeCompare(a.received));
  return JSON.stringify(out, null, 2);
}
