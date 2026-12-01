"""Lightweight single-page web dashboard for jarvis-brain (served at / and /ui)."""

DASHBOARD_HTML = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Джарвис — Панель управления</title>
  <style>
    :root {
      --bg: #0c111b;
      --card: #131b2b;
      --border: #233049;
      --text: #e6edf7;
      --muted: #8b9bb4;
      --accent: #38bdf8;
      --ok: #22c55e;
      --warn: #f59e0b;
      --err: #ef4444;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 20px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    .wrap { max-width: 1220px; margin: 0 auto; }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 18px;
      padding-bottom: 12px;
      border-bottom: 1px solid var(--border);
    }
    h1 { font-size: 22px; margin: 0; display: flex; align-items: center; gap: 10px; }
    .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--ok); display: inline-block; }
    .toolbar { display: flex; gap: 8px; flex-wrap: wrap; }
    button {
      background: #1d283d;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 7px 12px;
      font-size: 13px;
      cursor: pointer;
    }
    button:hover { border-color: var(--accent); }
    button.primary { background: #0284c7; border-color: #0284c7; }
    button.warn-on { background: rgba(245,158,11,.18); border-color: rgba(245,158,11,.6); color: #fcd34d; }
    button.danger { background: #7f1d1d; border-color: #991b1b; padding: 3px 8px; font-size: 12px; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }
    .pill {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 5px 12px;
      font-size: 12px;
      color: var(--muted);
    }
    .pill strong { color: var(--text); }
    .pill.on { border-color: rgba(34,197,94,.45); color: #86efac; }
    .pill.warn { border-color: rgba(245,158,11,.45); color: #fcd34d; }
    .pill.err { border-color: rgba(239,68,68,.55); color: #fca5a5; }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 16px;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 15px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .card h2 {
      margin: 0;
      font-size: 15px;
      color: var(--accent);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .row {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 8px;
      padding: 8px 10px;
      background: rgba(255,255,255,0.025);
      border-radius: 8px;
      font-size: 13px;
    }
    .sub { font-size: 11px; color: var(--muted); margin-top: 2px; }
    .empty { color: var(--muted); font-size: 13px; padding: 6px 2px; }
    form.inline { display: flex; gap: 6px; flex-wrap: wrap; }
    input {
      background: #0c111b;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 7px 10px;
      font-size: 13px;
      flex: 1;
      min-width: 110px;
    }
    .scroll { max-height: 290px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
    .toast {
      position: fixed; bottom: 18px; right: 18px;
      background: #1e293b; border: 1px solid var(--accent);
      padding: 10px 14px; border-radius: 10px; font-size: 13px;
      display: none; z-index: 99;
    }
  </style>
</head>
<body>
<div class="wrap">
  <header>
    <h1><span class="dot"></span> Джарвис Brain — Панель состояния</h1>
    <div class="toolbar">
      <button id="btnNight" onclick="toggleNight()">🌙 Ночь: ...</button>
      <button id="btnDnd" onclick="toggleDnd()">🔕 DND: ...</button>
      <button id="btnNightAuto" onclick="toggleNightAuto()">🕒 Авто-ночь: ...</button>
      <button onclick="flushDnd()">Сбросить DND-буфер</button>
      <button onclick="testTelegram()">Отправить тест в Telegram</button>
      <button class="primary" onclick="loadState()">Обновить</button>
    </div>
  </header>

  <div id="pills" class="pills"></div>

  <div class="grid">
    <section class="card">
      <h2>Профиль пользователя <span class="sub" id="profCount">0</span></h2>
      <form class="inline" onsubmit="addProfile(event)">
        <input id="pKey" placeholder="ключ (напр. city)" required>
        <input id="pVal" placeholder="значение (напр. Москва)" required>
        <button class="primary" type="submit">+</button>
      </form>
      <div id="profileList" class="scroll"></div>
    </section>

    <section class="card">
      <h2>Долговременная память (RAG) <span class="sub" id="memCount">0</span></h2>
      <form class="inline" onsubmit="addMemory(event)">
        <input id="mFact" placeholder="Новый факт для памяти..." required>
        <button class="primary" type="submit">Запомнить</button>
      </form>
      <div id="memoryList" class="scroll"></div>
    </section>

    <section class="card">
      <h2>Словарь произношения <span class="sub" id="pronCount">0</span></h2>
      <form class="inline" onsubmit="addPron(event)">
        <input id="prWord" placeholder="слово (напр. Jarvis)" required>
        <input id="prVal" placeholder="как читать (дж+арвис)" required>
        <button class="primary" type="submit">+</button>
      </form>
      <div id="pronList" class="scroll"></div>
    </section>

    <section class="card">
      <h2>Будильники, напоминания, календарь <span class="sub" id="schedCount">0</span></h2>
      <form class="inline" onsubmit="saveCalendar(event)">
        <input id="calUrl" placeholder="ICS URL календаря для брифинга (опционально)">
        <button class="primary" type="submit">Сохранить</button>
      </form>
      <div id="schedList" class="scroll"></div>
    </section>

    <section class="card">
      <h2>Ночной / DND буфер уведомлений <span class="sub" id="dndCount">0</span></h2>
      <div id="dndList" class="scroll"></div>
    </section>

    <section class="card">
      <h2>Недавние диалоги (скользящая память) <span class="sub" id="turnCount">0</span></h2>
      <div id="turnList" class="scroll"></div>
    </section>

    <section class="card">
      <h2>Самописные навыки (Sandbox) <span class="sub" id="skillCount">0</span></h2>
      <form class="inline" onsubmit="addSkill(event)">
        <input id="skPrompt" placeholder="Напиши навык: напр. дней до нового года..." required>
        <button class="primary" type="submit">Создать</button>
      </form>
      <div id="skillList" class="scroll"></div>
    </section>
  </div>
</div>
<div id="toast" class="toast"></div>

<script>
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg; el.style.display = 'block';
  setTimeout(() => el.style.display = 'none', 2800);
}
async function api(url, opts={}) {
  const r = await fetch(url, {headers: {'Content-Type': 'application/json'}, ...opts});
  return await r.json();
}
let lastModes = {night_mode: false, night_auto: true, dnd_mode: false};
async function loadState() {
  const d = await api('/ui/state');
  const sys = d.system || {};
  const h = d.health || {};
  const m = d.modes || {};
  lastModes = m;
  const bNight = document.getElementById('btnNight');
  const bDnd = document.getElementById('btnDnd');
  const bAuto = document.getElementById('btnNightAuto');
  if (bNight) {
    bNight.textContent = m.night_mode ? '🌙 Ночь: ВКЛ (нажмите, чтобы выкл)' : '🌙 Ночь: ВЫКЛ (включить)';
    bNight.className = m.night_mode ? 'warn-on' : '';
  }
  if (bDnd) {
    bDnd.textContent = m.dnd_mode ? '🔕 DND: ВКЛ (нажмите, чтобы выкл)' : '🔔 DND: ВЫКЛ (включить)';
    bDnd.className = m.dnd_mode ? 'warn-on' : '';
  }
  if (bAuto) {
    bAuto.textContent = m.night_auto ? '🕒 Авто-ночь (23–07): ВКЛ' : '🕒 Авто-ночь (23–07): ВЫКЛ';
    bAuto.className = m.night_auto ? '' : '';
  }
  const calEl = document.getElementById('calUrl');
  if (calEl && document.activeElement !== calEl && m.calendar_ics_url !== undefined) {
    calEl.value = m.calendar_ics_url || '';
  }
  const pills = [
    `<span class="pill">Load: <strong>${sys.load_1m ?? '-'}</strong></span>`,
    `<span class="pill">RAM: <strong>${sys.mem_used_pct ?? '-'}%</strong></span>`,
    `<span class="pill">Диск своб.: <strong>${sys.disk_free_gb ?? '-'} ГБ</strong></span>`,
    `<span class="pill ${h.telegram_configured ? 'on' : 'err'}">Telegram: <strong>${h.telegram_configured ? 'OK' : 'Нет токена'}</strong></span>`,
    `<span class="pill ${h.night_mode ? 'warn' : ''}">Ночь: <strong>${h.night_mode ? (m.night_manual ? 'Да (ручн.)' : 'Да (авто)') : 'Нет'}</strong></span>`,
    `<span class="pill ${h.dnd_mode ? 'warn' : ''}">DND: <strong>${h.dnd_mode ? 'Активен' : 'Нет'}</strong></span>`,
    `<span class="pill ${d.focus?.active ? 'on' : ''}">Фокус: <strong>${d.focus?.active ? Math.ceil(d.focus.remaining_sec/60) + ' мин' : 'Нет'}</strong></span>`,
  ];
  for (const [svc, ok] of Object.entries(d.services || {})) {
    pills.push(`<span class="pill ${ok ? 'on' : 'err'}">${esc(svc)}: <strong>${ok ? 'OK' : 'DOWN'}</strong></span>`);
  }
  document.getElementById('pills').innerHTML = pills.join('');

  // Profile
  document.getElementById('profCount').textContent = d.profile.length;
  document.getElementById('profileList').innerHTML = d.profile.length
    ? d.profile.map(p => `<div class="row"><div><strong>${esc(p.key_name)}</strong>: ${esc(p.value_text)}<div class="sub">${esc(p.category)} • ${esc(p.updated_at)}</div></div><button class="danger" onclick="delProfile('${esc(p.key_name)}')">×</button></div>`).join('')
    : '<div class="empty">Профиль пока пуст — Джарвис заполнит его из разговоров.</div>';

  // Memories
  document.getElementById('memCount').textContent = `${d.memories.length} (векторов: ${d.memories_with_vectors})`;
  document.getElementById('memoryList').innerHTML = d.memories.length
    ? d.memories.map(m => `<div class="row"><div>${esc(m.fact)}<div class="sub">${m.has_vector ? '✓ RAG-вектор' : 'лексический'} ${m.tags ? '• ' + esc(m.tags) : ''}</div></div><button class="danger" onclick="delMemory(${m.id})">×</button></div>`).join('')
    : '<div class="empty">Сохранённых фактов пока нет.</div>';

  // Pronunciations
  const prons = Object.entries(d.pronunciations || {});
  document.getElementById('pronCount').textContent = prons.length;
  document.getElementById('pronList').innerHTML = prons.length
    ? prons.map(([w, v]) => `<div class="row"><div><strong>${esc(w)}</strong> → ${esc(v)}</div><button class="danger" onclick="delPron('${esc(w)}')">×</button></div>`).join('')
    : '<div class="empty">Пользовательских правил произношения нет.</div>';

  // Scheduled (alarms, reminders, actions)
  const items = [];
  for (const a of d.alarms) items.push({lbl: `⏰ Будильник ${a.time_hhmm}${a.media_query ? ' (' + a.media_query + ')' : ''}`, sub: a.weekdays || 'однократно', act: `delAlarm(${a.id})`});
  for (const r of d.reminders) items.push({lbl: `🔔 ${r.text}`, sub: r.trigger_str, act: `delRem(${r.id})`});
  for (const s of d.scheduled_actions) items.push({lbl: `⚡ ${s.command_text}`, sub: s.trigger_str, act: `delAct(${s.id})`});
  document.getElementById('schedCount').textContent = items.length;
  document.getElementById('schedList').innerHTML = items.length
    ? items.map(it => `<div class="row"><div>${esc(it.lbl)}<div class="sub">${esc(it.sub)}</div></div><button class="danger" onclick="${it.act}">×</button></div>`).join('')
    : '<div class="empty">Нет активных будильников и отложенных команд.</div>';

  // DND buffer
  document.getElementById('dndCount').textContent = d.deferred_notifications.length;
  document.getElementById('dndList').innerHTML = d.deferred_notifications.length
    ? d.deferred_notifications.map(x => `<div class="row"><div>[${esc(x.source)}] ${esc(x.text)}<div class="sub">${esc(x.created_at)}</div></div></div>`).join('')
    : '<div class="empty">В буфере тишины ничего нет.</div>';

  // Recent turns
  document.getElementById('turnCount').textContent = d.recent_turns.length;
  document.getElementById('turnList').innerHTML = d.recent_turns.length
    ? [...d.recent_turns].reverse().map(t => `<div class="row"><div><strong>${t.role === 'user' ? 'Вы' : 'Джарвис'}:</strong> ${esc(t.text)}</div></div>`).join('')
    : '<div class="empty">За последние 24 ч диалогов не записано.</div>';

  // Skills
  const skills = d.skills || [];
  document.getElementById('skillCount').textContent = skills.length;
  document.getElementById('skillList').innerHTML = skills.length
    ? skills.map(s => `<div class="row"><div><strong>${esc(s.title)}</strong> <code>${esc(s.slug)}</code> (${s.enabled ? 'вкл' : 'выкл'}, вызовов: ${s.hits})<div class="sub">Триггеры: ${esc((s.triggers || []).join(', '))} • Тест: ${esc(s.last_test_output)}</div></div><div style="display:flex;gap:4px;"><button onclick="toggleSkill(${s.id})">${s.enabled ? 'Пауза' : 'Вкл'}</button><button class="danger" onclick="delSkill(${s.id})">×</button></div></div>`).join('')
    : '<div class="empty">Навыков пока нет — скажите «Джарвис, напиши себе навык ...»</div>';
}

async function addProfile(e) {
  e.preventDefault();
  await api('/ui/profile', {method:'POST', body: JSON.stringify({key_name: pKey.value, value_text: pVal.value, category: 'manual'})});
  pKey.value = ''; pVal.value = ''; loadState(); showToast('Профиль обновлён');
}
async function delProfile(k) { await api('/ui/profile/' + encodeURIComponent(k), {method:'DELETE'}); loadState(); }
async function addMemory(e) {
  e.preventDefault();
  await api('/memories/add', {method:'POST', body: JSON.stringify({fact: mFact.value, tags: ''})});
  mFact.value = ''; setTimeout(loadState, 600); showToast('Факт сохранён');
}
async function delMemory(id) { await api('/ui/memories/' + id, {method:'DELETE'}); loadState(); }
async function addPron(e) {
  e.preventDefault();
  await api('/ui/pronunciations', {method:'POST', body: JSON.stringify({word: prWord.value, pronunciation: prVal.value})});
  prWord.value = ''; prVal.value = ''; loadState(); showToast('Правило добавлено');
}
async function delPron(w) { await api('/ui/pronunciations/delete', {method:'POST', body: JSON.stringify({word: w})}); loadState(); }
async function delAlarm(id) { await api('/ui/alarms/' + id, {method:'DELETE'}); loadState(); }
async function delRem(id) { await api('/ui/reminders/' + id, {method:'DELETE'}); loadState(); }
async function delAct(id) { await api('/ui/actions/' + id, {method:'DELETE'}); loadState(); }
async function addSkill(e) {
  e.preventDefault();
  showToast('Генерирую и проверяю навык в песочнице...');
  const r = await api('/skills/create', {method:'POST', body: JSON.stringify({prompt: skPrompt.value})});
  skPrompt.value = ''; loadState();
  showToast(r.ok ? 'Навык создан и проверен!' : ('Ошибка: ' + r.message));
}
async function toggleSkill(id) { await api('/skills/' + id + '/toggle', {method:'POST'}); loadState(); }
async function delSkill(id) { await api('/skills/' + id, {method:'DELETE'}); loadState(); }
async function toggleNight() {
  const next = !lastModes.night_mode;
  const r = await api('/ui/modes', {method:'POST', body: JSON.stringify({night_mode: next})});
  await loadState();
  showToast(r.night_mode ? 'Ночной режим включён' : 'Ночной режим выключен');
}
async function toggleDnd() {
  const next = !lastModes.dnd_mode;
  const r = await api('/ui/modes', {method:'POST', body: JSON.stringify({dnd_mode: next})});
  await loadState();
  showToast(r.dnd_mode ? 'Режим DND включён' : 'Режим DND выключен');
}
async function toggleNightAuto() {
  const next = !lastModes.night_auto;
  const r = await api('/ui/modes', {method:'POST', body: JSON.stringify({night_auto: next})});
  await loadState();
  showToast(r.night_auto ? 'Авто-ночь (23–07) включена' : 'Авто-ночь (23–07) выключена');
}
async function saveCalendar(e) {
  e.preventDefault();
  await api('/ui/calendar', {method:'POST', body: JSON.stringify({ics_url: calUrl.value})});
  loadState();
  showToast(calUrl.value.trim() ? 'Календарь сохранён' : 'Календарь очищен');
}
async function flushDnd() { await api('/dnd/flush', {method:'POST'}); loadState(); showToast('Буфер очищен'); }
async function testTelegram() {
  const r = await api('/telegram/send', {method:'POST', body: JSON.stringify({text: 'Тестовое сообщение из веб-панели Джарвиса ✅'})});
  showToast(r.sent ? 'Отправлено в Telegram!' : ('Ошибка: ' + r.reason));
}

loadState();
setInterval(loadState, 15000);
</script>
</body>
</html>
"""
