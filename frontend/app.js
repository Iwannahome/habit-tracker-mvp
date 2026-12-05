// Если интерфейс открыт с самого сервера (/app-ui/), API берём оттуда же: так работает и локально, и в Docker.
const SAME_ORIGIN = location.protocol.startsWith('http') && location.pathname.startsWith('/app-ui');
const DEFAULT_API = SAME_ORIGIN ? location.origin : 'http://127.0.0.1:8000';
const PALETTE = ['#176b55', '#2f80ed', '#8e5bd9', '#e0782b', '#d6477a', '#b84242', '#4a5568'];
const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
const FLAME_TITLES = ['Серии нет', 'Искра', 'Огонёк', 'Костёр', 'Пожар', 'Вулкан'];
const $ = (selector) => document.querySelector(selector);

const state = {
  token: localStorage.getItem('habit_token'),
  username: localStorage.getItem('habit_username'),
  api: localStorage.getItem('habit_api') || DEFAULT_API,
  mode: 'login', archived: false, kindFilter: 'all', categoryFilter: '',
  habits: [], today: null, stats: null, overview: null,
  cal: { habitId: null, month: null },
};
const authView = $('#authView'), appView = $('#appView'), authForm = $('#authForm');
$('#apiHint').textContent = state.api;

/* ---------- вспомогательное ---------- */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = value;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value);
  }
  children.flat().forEach((child) => child != null && el.append(child));
  return el;
}
const safeColor = (c) => (/^#[0-9a-f]{6}$/i.test(c) ? c : PALETTE[0]);
const parseDay = (iso) => { const [y, m, d] = iso.split('-').map(Number); return new Date(y, m - 1, d); };
const fmtDay = (iso, options) => new Intl.DateTimeFormat('ru-RU', options).format(parseDay(iso));
function weekdaysText(days) {
  const key = days.join(',');
  if (days.length === 7) return 'Каждый день';
  if (key === '0,1,2,3,4') return 'Будни';
  if (key === '5,6') return 'Выходные';
  return days.map((d) => WEEKDAYS[d]).join(' ');
}
function flameEl(level, atRisk = false, streak = 0) {
  const el = h('span', { class: `flame${atRisk ? ' at-risk' : ''}`, 'data-level': String(level), 'aria-hidden': 'true', text: '🔥' });
  el.title = `${FLAME_TITLES[level]}${streak ? `: серия ${streak} дн.` : ''}${atRisk ? ' — отметьте сегодня, чтобы не потерять' : ''}`;
  return el;
}
function pluralDays(n) { const a = Math.abs(n) % 100, b = a % 10; return a > 10 && a < 20 ? 'дней' : b === 1 ? 'день' : b > 1 && b < 5 ? 'дня' : 'дней'; }

/* ---------- запросы к API ---------- */
function apiUrl(path) { return `${state.api.replace(/\/$/, '')}${path}`; }
async function request(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  let response;
  try { response = await fetch(apiUrl(path), { ...options, headers }); }
  catch { throw new Error('Не удалось связаться с сервером. Проверьте адрес API и доступность сервера.'); }
  if (response.status === 401 && state.token) { logout(false); throw new Error('Срок действия входа истёк. Войдите снова.'); }
  if (!response.ok) {
    let message = `Ошибка сервера (${response.status})`;
    try {
      const data = await response.json();
      if (typeof data.detail === 'string') message = data.detail;
      else if (Array.isArray(data.detail) && data.detail[0]?.msg) message = data.detail[0].msg;
    } catch { /* тело ответа не JSON */ }
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response.json();
}
function showMessage(selector, message) { $(selector).textContent = message || ''; }
function toast(message) {
  const el = $('#toast'); el.textContent = message; el.classList.add('show');
  window.clearTimeout(toast.timer); toast.timer = window.setTimeout(() => { el.classList.remove('show'); }, 5000);
}

/* ---------- вход и регистрация ---------- */
function setAuthMode(mode) {
  state.mode = mode;
  const login = mode === 'login';
  $('#loginTab').classList.toggle('is-active', login); $('#registerTab').classList.toggle('is-active', !login);
  $('#loginTab').setAttribute('aria-selected', String(login)); $('#registerTab').setAttribute('aria-selected', String(!login));
  $('#authSubmit').textContent = login ? 'Войти' : 'Создать аккаунт';
  $('#password').autocomplete = login ? 'current-password' : 'new-password';
  showMessage('#authMessage', '');
}
$('#loginTab').addEventListener('click', () => setAuthMode('login'));
$('#registerTab').addEventListener('click', () => setAuthMode('register'));
$('#apiSettings').addEventListener('click', () => {
  const value = prompt('Введите базовый адрес API (например, http://127.0.0.1:8000):', state.api);
  if (value && /^https?:\/\//i.test(value.trim())) { state.api = value.trim().replace(/\/$/, ''); localStorage.setItem('habit_api', state.api); $('#apiHint').textContent = state.api; }
  else if (value) showMessage('#authMessage', 'Адрес должен начинаться с http:// или https://');
});
authForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const submit = $('#authSubmit'); submit.disabled = true; submit.textContent = 'Подождите…'; showMessage('#authMessage', '');
  const payload = { username: $('#username').value.trim(), password: $('#password').value };
  try {
    if (state.mode === 'register') await request('/auth/register', { method: 'POST', body: JSON.stringify(payload) });
    const result = await request('/auth/login', { method: 'POST', body: JSON.stringify(payload) });
    state.token = result.access_token; state.username = payload.username;
    localStorage.setItem('habit_token', state.token); localStorage.setItem('habit_username', state.username);
    $('#password').value = ''; enterApp();
  } catch (error) { showMessage('#authMessage', error.message); }
  finally { submit.disabled = false; submit.textContent = state.mode === 'login' ? 'Войти' : 'Создать аккаунт'; }
});
function logout(show = true) {
  state.token = null; state.username = null;
  localStorage.removeItem('habit_token'); localStorage.removeItem('habit_username');
  appView.classList.add('hidden'); authView.classList.remove('hidden');
  if (show) showMessage('#authMessage', 'Вы вышли из аккаунта.');
}
$('#logoutBtn').addEventListener('click', () => logout());

/* ---------- вход в приложение и часовой пояс (NFR-6) ---------- */
async function syncTimezone() {
  // «Сегодня» считает сервер по часовому поясу пользователя, поэтому сообщаем ему пояс браузера.
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (!zone) return;
  try { await request('/me', { method: 'PATCH', body: JSON.stringify({ timezone: zone }) }); } catch { /* не критично: останется прежний пояс */ }
}
async function enterApp() {
  authView.classList.add('hidden'); appView.classList.remove('hidden');
  $('#userLabel').textContent = state.username || '';
  await syncTimezone();
  loadDashboard();
}

/* ---------- загрузка и отрисовка панели ---------- */
function setLoading(value) { $('#loadingState').classList.toggle('hidden', !value); }
async function loadDashboard(quiet = false) {
  if (!quiet) { setLoading(true); $('#habitList').innerHTML = ''; $('#emptyState').classList.add('hidden'); }
  try {
    const [habitsData, todayData, statsData, overviewData] = await Promise.all([
      request('/habits?include_archived=true'), request('/today'), request('/stats'), request('/stats/overview'),
    ]);
    state.habits = habitsData.habits; state.today = todayData; state.stats = statsData; state.overview = overviewData;
    renderDashboard();
    loadFeaturePanels();
    checkReminders();
  } catch (error) { toast(error.message); }
  finally { setLoading(false); }
}
function renderDashboard() {
  const active = state.habits.filter((x) => !x.archived);
  const completed = state.today?.done || 0, total = state.today?.total || 0;
  $('#todayLabel').textContent = state.today ? fmtDay(state.today.date, { weekday: 'long', day: 'numeric', month: 'long' }) : '';
  $('#doneCount').textContent = completed; $('#totalCount').textContent = total; $('#habitCount').textContent = active.length;
  $('#todayProgress').style.width = `${total ? (completed / total) * 100 : 0}%`;
  const stats = state.stats?.habits || [];
  const avg = stats.length ? stats.reduce((sum, item) => sum + item.rate_7_days, 0) / stats.length : 0;
  $('#weeklyRate').textContent = avg.toFixed(0);
  renderTopFlame(stats); renderCategories(); renderHabitList(); renderStats(); renderAnalytics();
  $('#archiveToggle').textContent = state.archived ? 'Активные' : 'Архив';
}
function renderTopFlame(stats) {
  const top = stats.reduce((best, s) => (s.current_streak > (best?.current_streak ?? 0) ? s : best), null);
  const flame = $('#topFlame'); flame.dataset.level = String(top ? top.flame_level : 0);
  $('#topStreak').textContent = top ? top.current_streak : 0;
  $('#topFlameNote').textContent = top ? top.name : 'Начните серию сегодня';
}
function renderCategories() {
  const categories = [...new Set(state.habits.map((x) => x.category).filter(Boolean))].sort();
  if (state.categoryFilter && !categories.includes(state.categoryFilter)) state.categoryFilter = '';
  const select = $('#categoryFilter'); select.innerHTML = '';
  select.append(h('option', { value: '', text: 'Все категории' }));
  categories.forEach((c) => select.append(h('option', { value: c, text: c })));
  select.value = state.categoryFilter;
  $('#categoryList').innerHTML = ''; categories.forEach((c) => $('#categoryList').append(h('option', { value: c })));
}
function renderHabitList() {
  const todayMap = new Map((state.today?.habits || []).map((x) => [x.id, x]));
  const visible = state.habits.filter((x) => x.archived === state.archived
    && (state.kindFilter === 'all' || x.kind === state.kindFilter)
    && (!state.categoryFilter || x.category === state.categoryFilter));
  const list = $('#habitList'); list.innerHTML = '';
  visible.forEach((habit, index) => {
    const item = habitItem(habit, todayMap.get(habit.id));
    item.style.setProperty('--item-index', String(Math.min(index, 10)));
    list.append(item);
  });
  const empty = $('#emptyState'), nothing = visible.length === 0;
  empty.classList.toggle('hidden', !nothing);
  const filtered = state.kindFilter !== 'all' || state.categoryFilter;
  if (nothing && state.archived) { setEmpty('Архив пуст', 'Перенесённые в архив привычки появятся здесь.', false); }
  else if (nothing && filtered) { setEmpty('Ничего не найдено', 'Для выбранного фильтра нет привычек.', false); }
  else { setEmpty('Пока нет привычек', 'Добавьте первую привычку — и начните формировать свой ритм.', true); }
}
function setEmpty(title, text, showButton) {
  $('#emptyState h3').textContent = title; $('#emptyState p').textContent = text;
  $('#emptyState button').classList.toggle('hidden', !showButton);
}
function habitItem(habit, today) {
  const bad = habit.kind === 'bad';
  const done = Boolean(today?.done), scheduled = today ? today.scheduled : habit.scheduled_today !== false;
  const color = safeColor(habit.color);
  const check = h('button', {
    class: `check-button${done ? ' done' : ''}`, type: 'button', text: bad ? '✕' : '✓',
    style: `--habit-color:${color}`,
    'aria-label': done ? `Снять отметку: ${habit.name}` : bad ? `Удержался сегодня: ${habit.name}` : `Отметить выполненной: ${habit.name}`,
    onclick: () => toggleCheckin(habit, done),
  });
  if (habit.archived || !scheduled) check.disabled = true;
  const badges = h('div', { class: 'habit-badges' },
    h('span', { class: `badge badge-${habit.kind}`, text: bad ? 'Вредная' : 'Полезная' }),
    h('span', { class: 'badge', text: weekdaysText(habit.weekdays) }),
    habit.category ? h('span', { class: 'badge badge-cat', text: habit.category }) : null,
    !habit.archived && !scheduled ? h('span', { class: 'badge badge-off', text: 'Не сегодня' }) : null);
  const streak = today && today.current_streak > 0
    ? h('span', { class: 'habit-streak' }, flameEl(today.flame_level, today.flame_at_risk, today.current_streak), ` ${today.current_streak}`)
    : null;
  const info = h('div', {},
    h('p', { class: 'habit-name' }, habit.name, streak ? ' ' : null, streak),
    h('p', { class: 'habit-description', text: habit.description || (habit.archived ? 'В архиве' : bad ? 'Каждый день без этого — победа' : 'Небольшой шаг к большой цели') }),
    badges);
  const actions = h('div', { class: 'habit-actions' },
    actionButton('📅', `Календарь: ${habit.name}`, () => openCalendar(habit)),
    actionButton('✎', `Изменить: ${habit.name}`, () => openHabitDialog(habit)),
    actionButton(habit.archived ? '↩' : '▣', habit.archived ? 'Вернуть из архива' : 'В архив', () => archiveHabit(habit)),
    actionButton('×', `Удалить: ${habit.name}`, () => deleteHabit(habit.id), true));
  return h('article', { class: `habit-item${done ? ' is-done' : ''}${!scheduled && !habit.archived ? ' is-off' : ''}`, style: `--habit-color:${color}` }, check, info, actions);
}
function actionButton(label, title, callback, danger = false) {
  const button = h('button', { type: 'button', class: 'icon-button', text: label, title, 'aria-label': title, onclick: callback });
  if (danger) button.style.color = 'var(--red)';
  return button;
}

/* ---------- статистика по привычкам ---------- */
function renderStats() {
  const container = $('#statsList'); container.innerHTML = '';
  const stats = state.stats?.habits || [];
  if (!stats.length) { container.append(h('p', { class: 'muted', text: 'Статистика появится после добавления привычек.' })); return; }
  stats.forEach((item) => {
    const next = item.next_flame;
    container.append(h('article', { class: 'stat-row' },
      h('div', { class: 'stat-row-top' },
        h('span', { class: 'stat-row-name' }, flameEl(item.flame_level, item.flame_at_risk, item.current_streak), ` ${item.name}`),
        h('span', { text: `${item.rate_7_days}%` })),
      h('div', { class: 'stat-metrics' }, metric(item.current_streak, 'Текущая серия'), metric(item.best_streak, 'Лучшая серия'), metric(`${item.rate_30_days}%`, 'За 30 дней')),
      h('p', { class: 'stat-next', text: next ? `До уровня «${FLAME_TITLES[next[1]]}» — ещё ${next[0]} ${pluralDays(next[0])}` : 'Максимальный уровень огонька!' })));
  });
}
function metric(value, label) { return h('div', { class: 'metric' }, h('strong', { text: String(value) }), h('span', { text: label })); }

/* ---------- общая аналитика ---------- */
function renderAnalytics() {
  const o = state.overview; if (!o) return;
  const tiles = $('#analyticsTiles'); tiles.innerHTML = '';
  [
    [o.total_checkins, 'Всего отметок'],
    [o.perfect_days_30, 'Идеальных дней за 30 дней'],
    [o.best_weekday || '—', 'Лучший день недели'],
    [o.top_best ? `${o.top_best.streak} дн.` : '—', o.top_best ? `Рекорд: ${o.top_best.name}` : 'Рекордная серия'],
    [o.best_rate ? `${o.best_rate.rate}%` : '—', o.best_rate ? `Лучший результат: ${o.best_rate.name}` : 'Лучший результат за 30 дней'],
    [o.worst_rate ? `${o.worst_rate.rate}%` : '—', o.worst_rate ? `Есть потенциал: ${o.worst_rate.name}` : 'Результат за 30 дней'],
  ].forEach(([value, label]) => tiles.append(h('div', { class: 'tile' }, h('strong', { text: String(value) }), h('span', { text: label }))));

  const trend = $('#trendBars'); trend.innerHTML = '';
  o.trend.forEach((week) => trend.append(bar(week.rate, fmtDay(week.from, { day: '2-digit', month: '2-digit' }), `${week.rate}%`, `Неделя ${fmtDay(week.from, { day: 'numeric', month: 'short' })} – ${fmtDay(week.to, { day: 'numeric', month: 'short' })}: ${week.rate}%`)));

  const wd = $('#weekdayBars'); wd.innerHTML = '';
  o.weekdays.forEach((day) => wd.append(bar(day.rate, day.name, `${Math.round(day.rate)}%`, `${day.name}: выполнено ${day.done} из ${day.planned}`, day.name === o.best_weekday)));
  $('#weekdayNote').textContent = o.best_weekday ? `Лучше всего у вас получается по дням: ${o.best_weekday}` : 'Когда вам проще всего держать ритм';

  const map = $('#heatmap'); map.innerHTML = '';
  o.heatmap.days.forEach((cell, index) => {
    const el = h('span', { class: 'heat', 'data-level': String(cell.level), title: `${fmtDay(cell.date, { day: 'numeric', month: 'long' })}: ${cell.done} из ${cell.planned}` });
    if (index === 0) el.style.gridRowStart = String(o.heatmap.first_weekday + 1);
    map.append(el);
  });

  const compare = $('#kindCompare'); compare.innerHTML = '';
  [['good', 'Полезные привычки', 'Лучшая серия'], ['bad', 'Вредные привычки', 'Лучшая серия без срыва']].forEach(([kind, title, streakLabel]) => {
    const k = o.by_kind[kind];
    compare.append(h('div', { class: `kind-card kind-${kind}` }, h('h4', { text: title }),
      k.habits ? h('div', { class: 'stat-metrics four' }, metric(k.habits, 'Привычек'), metric(`${k.avg_rate_30}%`, 'За 30 дней'), metric(k.best_streak, streakLabel), metric(k.checkins, 'Отметок'))
        : h('p', { class: 'muted', text: kind === 'good' ? 'Добавьте полезную привычку.' : 'Нет вредных привычек — отлично. Или добавьте одну, чтобы следить за прогрессом.' })));
  });
}
function bar(percent, label, valueText, title, accent = false) {
  const fill = h('span', { class: 'bar-fill' }); fill.style.height = `${Math.max(2, Math.min(100, percent))}%`;
  return h('div', { class: `bar${accent ? ' accent' : ''}`, title }, h('span', { class: 'bar-value', text: valueText }), h('div', { class: 'bar-track' }, fill), h('span', { class: 'bar-label', text: label }));
}

/* ---------- отметки ---------- */
async function toggleCheckin(habit, done) {
  const day = state.today.date; // день определяет сервер по часовому поясу пользователя
  try {
    await request(`/habits/${habit.id}/checkins/${day}`, { method: done ? 'DELETE' : 'PUT' });
    await loadDashboard(true);
    const streak = state.stats.habits.find((x) => x.habit_id === habit.id)?.current_streak || 0;
    if (done) toast('Отметка снята');
    else if (habit.kind === 'bad') toast(streak > 1 ? `Держитесь! Дней подряд без срыва: ${streak}` : 'Отлично, первый день без этого!');
    else toast(streak > 1 ? `🔥 Серия: ${streak} ${pluralDays(streak)} подряд!` : 'Привычка отмечена выполненной');
  } catch (error) { toast(error.message); }
}

/* ---------- напоминания (US-10) ---------- */
function updateNotificationStatus() {
  const status = !('Notification' in window)
    ? 'Этот браузер не поддерживает уведомления.'
    : Notification.permission === 'granted'
      ? 'Уведомления разрешены.'
      : Notification.permission === 'denied'
        ? 'Уведомления заблокированы в настройках браузера.'
        : 'Разрешение ещё не выдано.';
  $('#notificationStatus').textContent = status;
}
$('#enableNotifications').addEventListener('click', async () => {
  if (!('Notification' in window)) { updateNotificationStatus(); return; }
  try { await Notification.requestPermission(); updateNotificationStatus(); }
  catch { $('#notificationStatus').textContent = 'Не удалось запросить разрешение.'; }
});
function checkReminders() {
  if (!state.token || !state.today || !('Notification' in window) || Notification.permission !== 'granted') return;
  const now = new Date();
  const currentTime = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
  const today = state.today.date;
  const doneIds = new Set((state.today.habits || []).filter((item) => item.done).map((item) => item.id));
  state.habits.filter((habit) => !habit.archived && habit.reminder_time === currentTime && !doneIds.has(habit.id))
    .filter((habit) => (habit.weekdays || []).includes((now.getDay() + 6) % 7))
    .forEach((habit) => {
      const key = `habit_reminder_${habit.id}_${today}`;
      if (localStorage.getItem(key)) return;
      new Notification('Время вашей привычки', { body: habit.name, tag: key });
      localStorage.setItem(key, 'sent');
    });
}
window.setInterval(checkReminders, 30000);

/* ---------- форма привычки ---------- */
function buildPickers() {
  const picker = $('#weekdayPicker');
  WEEKDAYS.forEach((name, index) => picker.append(h('label', { class: 'day-chip' }, h('input', { type: 'checkbox', name: 'habitDay', value: String(index), checked: '' }), h('span', { text: name }))));
  const swatches = $('#swatches');
  PALETTE.forEach((color, index) => swatches.append(h('label', { class: 'swatch', style: `--c:${color}`, title: color }, h('input', { type: 'radio', name: 'habitColor', value: color, ...(index === 0 ? { checked: '' } : {}) }), h('span', { 'aria-hidden': 'true' }))));
}
const setDays = (days) => document.querySelectorAll('input[name="habitDay"]').forEach((box) => { box.checked = days.includes(Number(box.value)); });
const selectedDays = () => [...document.querySelectorAll('input[name="habitDay"]:checked')].map((box) => Number(box.value));
function updateKindHint() {
  const bad = document.querySelector('input[name="habitKind"]:checked').value === 'bad';
  $('#kindHint').textContent = bad ? 'Отметка — «удержался сегодня». Серия считает дни без срыва.' : 'Отметка — «сделал сегодня».';
}
document.querySelectorAll('input[name="habitKind"]').forEach((radio) => radio.addEventListener('change', updateKindHint));
$('#daysAll').addEventListener('click', () => setDays([0, 1, 2, 3, 4, 5, 6]));
$('#daysWork').addEventListener('click', () => setDays([0, 1, 2, 3, 4]));
$('#daysWeekend').addEventListener('click', () => setDays([5, 6]));
function openHabitDialog(habit = null) {
  $('#habitId').value = habit?.id || ''; $('#habitName').value = habit?.name || ''; $('#habitDescription').value = habit?.description || '';
  $('#habitCategory').value = habit?.category || '';
  $('#habitReminder').value = habit?.reminder_time || '';
  updateNotificationStatus();
  document.querySelector(`input[name="habitKind"][value="${habit?.kind || 'good'}"]`).checked = true; updateKindHint();
  setDays(habit?.weekdays || [0, 1, 2, 3, 4, 5, 6]);
  const color = safeColor(habit?.color); document.querySelector(`input[name="habitColor"][value="${color}"]`).checked = true;
  $('#dialogTitle').textContent = habit ? 'Изменить привычку' : 'Новая привычка';
  showMessage('#habitMessage', ''); $('#habitDialog').showModal(); $('#habitName').focus();
}
$('#addHabitBtn').addEventListener('click', () => openHabitDialog()); $('#emptyAddBtn').addEventListener('click', () => openHabitDialog());
$('#closeDialog').addEventListener('click', () => $('#habitDialog').close()); $('#cancelDialog').addEventListener('click', () => $('#habitDialog').close());
$('#habitForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const id = $('#habitId').value, weekdays = selectedDays();
  if (!weekdays.length) { showMessage('#habitMessage', 'Выберите хотя бы один день недели.'); return; }
  const payload = {
    name: $('#habitName').value.trim(), description: $('#habitDescription').value.trim(),
    kind: document.querySelector('input[name="habitKind"]:checked').value, weekdays,
    color: document.querySelector('input[name="habitColor"]:checked').value, category: $('#habitCategory').value.trim(),
    reminder_time: $('#habitReminder').value || null,
  };
  const save = $('#saveHabit'); save.disabled = true; save.textContent = 'Сохраняем…';
  try {
    await request(id ? `/habits/${id}` : '/habits', { method: id ? 'PATCH' : 'POST', body: JSON.stringify(payload) });
    $('#habitDialog').close(); await loadDashboard(true); toast(id ? 'Изменения сохранены' : 'Привычка добавлена');
  } catch (error) { showMessage('#habitMessage', error.message); }
  finally { save.disabled = false; save.textContent = 'Сохранить'; }
});
async function archiveHabit(habit) {
  try { await request(`/habits/${habit.id}`, { method: 'PATCH', body: JSON.stringify({ archived: !habit.archived }) }); await loadDashboard(true); toast(habit.archived ? 'Привычка возвращена' : 'Привычка перенесена в архив'); }
  catch (error) { toast(error.message); }
}
async function deleteHabit(id) {
  if (!confirm('Удалить привычку вместе со всей историей отметок?')) return;
  try { await request(`/habits/${id}`, { method: 'DELETE' }); await loadDashboard(true); toast('Привычка удалена'); }
  catch (error) { toast(error.message); }
}

/* ---------- фильтры ---------- */
$('#archiveToggle').addEventListener('click', () => { state.archived = !state.archived; renderHabitList(); $('#archiveToggle').textContent = state.archived ? 'Активные' : 'Архив'; });
document.querySelectorAll('.chip').forEach((chip) => chip.addEventListener('click', () => {
  state.kindFilter = chip.dataset.kind;
  document.querySelectorAll('.chip').forEach((c) => c.classList.toggle('is-active', c === chip));
  renderHabitList();
}));
$('#categoryFilter').addEventListener('change', (event) => { state.categoryFilter = event.target.value; renderHabitList(); });

/* ---------- календарь привычки (US-8, US-7) ---------- */
const calHead = document.querySelector('.cal-head');
WEEKDAYS.forEach((name) => calHead.append(h('span', { text: name })));
function shiftMonth(month, delta) {
  const [y, m] = month.split('-').map(Number); const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}
async function openCalendar(habit) {
  state.cal = { habitId: habit.id, month: state.today ? state.today.date.slice(0, 7) : null };
  $('#calTitle').textContent = habit.name; $('#calKind').textContent = habit.kind === 'bad' ? 'ВРЕДНАЯ ПРИВЫЧКА' : 'ПОЛЕЗНАЯ ПРИВЫЧКА';
  $('#calendarDialog').showModal(); await loadCalendar();
}
async function loadCalendar() {
  const { habitId, month } = state.cal; const grid = $('#calGrid');
  try {
    const cal = await request(`/habits/${habitId}/calendar${month ? `?month=${month}` : ''}`);
    state.cal.month = cal.month; state.cal.data = cal;
    const label = fmtDay(`${cal.month}-01`, { month: 'long', year: 'numeric' }).replace(/\s*г\.?$/, '');
    $('#calMonth').textContent = label.charAt(0).toUpperCase() + label.slice(1);
    grid.innerHTML = '';
    for (let i = 0; i < cal.first_weekday; i += 1) grid.append(h('span', { class: 'cal-cell empty' }));
    const color = safeColor(cal.color);
    cal.days.forEach((cell) => {
      const classes = ['cal-cell', cell.done ? 'done' : '', cell.scheduled ? '' : 'off', cell.future ? 'future' : '', cell.scheduled && !cell.done && !cell.future ? 'missed' : ''].filter(Boolean).join(' ');
      const number = Number(cell.date.slice(8));
      const props = { class: classes, style: `--habit-color:${color}`, text: String(number), title: `${fmtDay(cell.date, { day: 'numeric', month: 'long' })}${cell.done ? ' — выполнено' : ''}` };
      grid.append(cell.editable
        ? h('button', { ...props, type: 'button', 'aria-label': `${props.title}. ${cell.done ? 'Снять отметку' : 'Отметить'}`, onclick: () => toggleCalendarDay(cell) })
        : h('span', props));
    });
    $('#calSummary').textContent = `Выполнено ${cal.done} из ${cal.planned} запланированных дней (${cal.rate}%)`;
    $('#calNext').disabled = cal.month >= (state.today?.date || '').slice(0, 7) && Boolean(state.today);
  } catch (error) { toast(error.message); }
}
async function toggleCalendarDay(cell) {
  try {
    await request(`/habits/${state.cal.habitId}/checkins/${cell.date}`, { method: cell.done ? 'DELETE' : 'PUT' });
    await Promise.all([loadCalendar(), loadDashboard(true)]);
  } catch (error) { toast(error.message); }
}
$('#calPrev').addEventListener('click', () => { state.cal.month = shiftMonth(state.cal.month, -1); loadCalendar(); });
$('#calNext').addEventListener('click', () => { state.cal.month = shiftMonth(state.cal.month, 1); loadCalendar(); });
$('#closeCalendar').addEventListener('click', () => $('#calendarDialog').close());

buildPickers();
if (state.token) enterApp(); else setAuthMode('login');


/* ---------- расширенные функции этапа 4 ---------- */
const THEME_LABELS = { light: 'светлая', dark: 'тёмная', system: 'авто' };
let currentTheme = 'system';

function applyTheme(theme) {
  currentTheme = theme;
  document.documentElement.dataset.theme = theme === 'system'
    ? (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
    : theme;
  const button = $('#themeToggle');
  if (button) button.textContent = `Тема: ${THEME_LABELS[theme]}`;
}
async function loadTheme() {
  try {
    const data = await request('/settings');
    applyTheme(data.theme || 'system');
  } catch { applyTheme('system'); }
}
$('#themeToggle')?.addEventListener('click', async () => {
  const next = currentTheme === 'system' ? 'dark' : currentTheme === 'dark' ? 'light' : 'system';
  try {
    const data = await request('/settings', { method: 'PATCH', body: JSON.stringify({ theme: next }) });
    applyTheme(data.theme);
  } catch (error) { toast(error.message); }
});
window.matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', () => {
  if (currentTheme === 'system') applyTheme('system');
});

async function loadFeaturePanels() {
  try {
    const [achievements, routines] = await Promise.all([request('/achievements'), request('/routines')]);
    renderAchievements(achievements);
    renderRoutines(routines.routines);
  } catch (error) { toast(error.message); }
}
function renderAchievements(data) {
  $('#achievementCount').textContent = `${data.unlocked}/${data.total}`;
  const list = $('#achievementList'); list.innerHTML = '';
  data.items.forEach((item) => {
    list.append(h('article', { class: `achievement${item.unlocked ? ' unlocked' : ''}`, title: item.description },
      h('span', { class: 'achievement-icon', text: item.icon }),
      h('span', { class: 'achievement-title', text: item.title }),
      h('span', { class: 'achievement-description', text: item.unlocked ? 'Получено' : item.description })));
  });
}
function renderRoutines(items) {
  const list = $('#routineList'); list.innerHTML = '';
  if (!items.length) {
    list.append(h('p', { class: 'muted', text: 'Пока нет ритуалов. Создайте последовательность из привычек.' }));
    return;
  }
  items.forEach((routine) => {
    const card = h('article', { class: 'routine-card' },
      h('div', { class: 'routine-card-head' },
        h('div', {}, h('strong', { text: routine.name }), h('p', { class: 'muted', text: routine.description || `${routine.habits.length} привычек` })),
        actionButton('×', `Удалить ритуал ${routine.name}`, async () => {
          if (!confirm(`Удалить ритуал «${routine.name}»? Сами привычки останутся.`)) return;
          try { await request(`/routines/${routine.id}`, { method: 'DELETE' }); await loadFeaturePanels(); toast('Ритуал удалён'); }
          catch (error) { toast(error.message); }
        }, true)),
      h('ol', { class: 'routine-items' }, ...routine.habits.map((habit) => h('li', { text: habit.name }))));
    list.append(card);
  });
}
$('#addRoutine')?.addEventListener('click', async () => {
  const active = state.habits.filter((habit) => !habit.archived);
  if (!active.length) { toast('Сначала создайте хотя бы одну привычку'); return; }
  const lines = active.map((habit, index) => `${index + 1}. ${habit.name}`).join('\n');
  const name = prompt(`Название ритуала (например, Утро):`);
  if (!name?.trim()) return;
  const description = prompt('Краткое описание (необязательно):') || '';
  const selection = prompt(`Введите номера привычек через запятую:\n${lines}`);
  if (!selection?.trim()) return;
  const indexes = selection.split(',').map((value) => Number(value.trim()));
  if (indexes.some((value) => !Number.isInteger(value) || value < 1 || value > active.length)) {
    toast('Проверьте номера привычек'); return;
  }
  const habit_ids = [...new Set(indexes)].map((value) => active[value - 1].id);
  try {
    await request('/routines', { method: 'POST', body: JSON.stringify({ name: name.trim(), description, habit_ids }) });
    await loadFeaturePanels(); toast('Ритуал создан');
  } catch (error) { toast(error.message); }
});

$('#exportBackup')?.addEventListener('click', async () => {
  try {
    const data = await request('/backup/export');
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = h('a', { href: url, download: `habit-tracker-backup-${new Date().toISOString().slice(0, 10)}.json` });
    document.body.append(link); link.click(); link.remove(); URL.revokeObjectURL(url);
    toast('Резервная копия скачана');
  } catch (error) { toast(error.message); }
});
$('#importBackup')?.addEventListener('click', () => $('#backupFile').click());
$('#backupFile')?.addEventListener('change', async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const data = JSON.parse(await file.text());
    if (!data || data.version !== 1 || !Array.isArray(data.habits)) throw new Error('Файл не похож на резервную копию Habit Tracker');
    const mode = confirm('Нажмите «ОК», чтобы объединить данные с текущими. Нажмите «Отмена», чтобы заменить текущие привычки и историю данными из файла.') ? 'merge' : 'replace';
    const count = data.habits.length;
    if (mode === 'replace' && !confirm('Последнее подтверждение: текущие привычки и отметки будут заменены. Продолжить?')) return;
    await request('/backup/restore', { method: 'POST', body: JSON.stringify({ ...data, mode }) });
    await loadDashboard(true); await loadFeaturePanels(); toast(`Восстановлено привычек: ${count}`);
  } catch (error) { toast(error.message || 'Не удалось прочитать файл'); }
  finally { event.target.value = ''; }
});

async function registerPwa() {
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
    try { await navigator.serviceWorker.register('./sw.js'); } catch { /* PWA не влияет на работу приложения */ }
  }
}
loadTheme();
registerPwa();

let pendingInstallPrompt = null;
window.addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault();
  pendingInstallPrompt = event;
  if (!$('#installPwa')) {
    const button = h('button', { id: 'installPwa', class: 'btn btn-small btn-soft', type: 'button', text: 'Установить' });
    $('#themeToggle')?.after(button);
    button.addEventListener('click', async () => {
      if (!pendingInstallPrompt) return;
      pendingInstallPrompt.prompt();
      await pendingInstallPrompt.userChoice;
      pendingInstallPrompt = null;
      button.remove();
    });
  }
});
window.addEventListener('appinstalled', () => { $('#installPwa')?.remove(); toast('Приложение установлено'); });
