const DEFAULT_API = 'http://127.0.0.1:8001';
const $ = (selector) => document.querySelector(selector);
const state = { token: localStorage.getItem('habit_token'), username: localStorage.getItem('habit_username'), api: localStorage.getItem('habit_api') || DEFAULT_API, mode: 'login', archived: false, habits: [], today: null, stats: null };
const authView = $('#authView'), appView = $('#appView'), authForm = $('#authForm');
$('#apiHint').textContent = state.api;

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
    try { const data = await response.json(); message = typeof data.detail === 'string' ? data.detail : message; } catch {}
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response.json();
}
function showMessage(selector, message) { $(selector).textContent = message || ''; }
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
  event.preventDefault(); const submit = $('#authSubmit'); submit.disabled = true; submit.textContent = 'Подождите…'; showMessage('#authMessage', '');
  const payload = { username: $('#username').value.trim(), password: $('#password').value };
  try {
    if (state.mode === 'register') await request('/auth/register', { method: 'POST', body: JSON.stringify(payload) });
    const result = await request('/auth/login', { method: 'POST', body: JSON.stringify(payload) });
    state.token = result.access_token; state.username = payload.username; localStorage.setItem('habit_token', state.token); localStorage.setItem('habit_username', state.username);
    $('#password').value = ''; enterApp();
  } catch (error) { showMessage('#authMessage', error.message); }
  finally { submit.disabled = false; submit.textContent = state.mode === 'login' ? 'Войти' : 'Создать аккаунт'; }
});
function logout(show = true) { state.token = null; state.username = null; localStorage.removeItem('habit_token'); localStorage.removeItem('habit_username'); appView.classList.add('hidden'); authView.classList.remove('hidden'); if (show) showMessage('#authMessage', 'Вы вышли из аккаунта.'); }
$('#logoutBtn').addEventListener('click', () => logout());
function enterApp() { authView.classList.add('hidden'); appView.classList.remove('hidden'); $('#userLabel').textContent = state.username || ''; $('#todayLabel').textContent = new Intl.DateTimeFormat('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' }).format(new Date()); loadDashboard(); }
function setLoading(value) { $('#loadingState').classList.toggle('hidden', !value); }
function toast(message) { const el = $('#toast'); el.textContent = message; el.classList.add('show'); window.clearTimeout(toast.timer); toast.timer = window.setTimeout(() => el.classList.remove('show'), 2600); }
async function loadDashboard() {
  setLoading(true); $('#habitList').innerHTML = ''; $('#emptyState').classList.add('hidden');
  try {
    const [habitsData, todayData, statsData] = await Promise.all([request(`/habits?include_archived=${state.archived}`), request('/today'), request('/stats')]);
    state.habits = habitsData.habits; state.today = todayData; state.stats = statsData; renderDashboard();
  } catch (error) { toast(error.message); if (!state.token) return; }
  finally { setLoading(false); }
}
function renderDashboard() {
  const active = state.habits.filter(h => !h.archived); const visibleHabits = state.habits.filter(h => state.archived ? h.archived : !h.archived); const completed = state.today?.done || 0; const total = state.today?.total || 0;
  $('#doneCount').textContent = completed; $('#totalCount').textContent = total; $('#habitCount').textContent = active.length;
  $('#todayProgress').style.width = `${total ? completed / total * 100 : 0}%`;
  const stats = state.stats?.habits || []; const avg = stats.length ? stats.reduce((sum, item) => sum + item.rate_7_days, 0) / stats.length : 0;
  $('#weeklyRate').textContent = avg.toFixed(0);
  const todayMap = new Map((state.today?.habits || []).map(h => [h.id, h.done]));
  const list = $('#habitList'); list.innerHTML = '';
  visibleHabits.forEach(habit => {
    const done = Boolean(todayMap.get(habit.id)); const item = document.createElement('article'); item.className = `habit-item${done ? ' is-done' : ''}`;
    const check = document.createElement('button'); check.className = `check-button${done ? ' done' : ''}`; check.type = 'button'; check.textContent = '✓'; check.setAttribute('aria-label', done ? `Снять отметку: ${habit.name}` : `Отметить выполненной: ${habit.name}`); check.addEventListener('click', () => toggleCheckin(habit.id, done));
    const info = document.createElement('div'); const name = document.createElement('p'); name.className = 'habit-name'; name.textContent = habit.name; const desc = document.createElement('p'); desc.className = 'habit-description'; desc.textContent = habit.description || (habit.archived ? 'В архиве' : 'Небольшой шаг к большой цели'); info.append(name, desc);
    const actions = document.createElement('div'); actions.className = 'habit-actions';
    actions.append(actionButton('✎', `Изменить: ${habit.name}`, () => openHabitDialog(habit)), actionButton(habit.archived ? '↩' : '▣', habit.archived ? 'Вернуть из архива' : 'В архив', () => archiveHabit(habit)));
    if (habit.archived) check.disabled = true;
    actions.append(actionButton('×', `Удалить: ${habit.name}`, () => deleteHabit(habit.id), true)); item.append(check, info, actions); list.append(item);
  });
  $('#emptyState').classList.toggle('hidden', visibleHabits.length > 0);
  if (state.archived && visibleHabits.length === 0) { $('#emptyState').classList.remove('hidden'); $('#emptyState h3').textContent = 'Архив пуст'; $('#emptyState p').textContent = 'Перенесённые в архив привычки появятся здесь.'; $('#emptyState button').classList.add('hidden'); } else { $('#emptyState h3').textContent = 'Пока нет привычек'; $('#emptyState p').textContent = 'Добавьте первую привычку — и начните формировать свой ритм.'; $('#emptyState button').classList.remove('hidden'); }
  renderStats(); $('#archiveToggle').textContent = state.archived ? 'Активные' : 'Архив';
}
function actionButton(label, title, callback, danger = false) { const button = document.createElement('button'); button.type = 'button'; button.className = 'icon-button'; button.textContent = label; button.title = title; button.setAttribute('aria-label', title); if (danger) button.style.color = 'var(--red)'; button.addEventListener('click', callback); return button; }
function renderStats() {
  const container = $('#statsList'); container.innerHTML = ''; const stats = state.stats?.habits || [];
  if (!stats.length) { container.innerHTML = '<p class="muted">Статистика появится после добавления привычек.</p>'; return; }
  stats.forEach(item => { const row = document.createElement('article'); row.className = 'stat-row'; const top = document.createElement('div'); top.className = 'stat-row-top'; const name = document.createElement('span'); name.className = 'stat-row-name'; name.textContent = item.name; const rate = document.createElement('span'); rate.textContent = `${item.rate_7_days}%`; top.append(name, rate); const metrics = document.createElement('div'); metrics.className = 'stat-metrics'; metrics.append(metric(item.current_streak, 'Текущая серия'), metric(item.best_streak, 'Лучшая серия'), metric(`${item.rate_30_days}%`, 'За 30 дней')); row.append(top, metrics); container.append(row); });
}
function metric(value, label) { const el = document.createElement('div'); el.className = 'metric'; const strong = document.createElement('strong'); strong.textContent = value; const caption = document.createElement('span'); caption.textContent = label; el.append(strong, caption); return el; }
async function toggleCheckin(id, done) { const now = new Date(); const day = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,'0')}-${String(now.getDate()).padStart(2,'0')}`; try { await request(`/habits/${id}/checkins/${day}`, { method: done ? 'DELETE' : 'PUT' }); await loadDashboard(); toast(done ? 'Отметка снята' : 'Привычка отмечена выполненной'); } catch (error) { toast(error.message); } }
function openHabitDialog(habit = null) { $('#habitId').value = habit?.id || ''; $('#habitName').value = habit?.name || ''; $('#habitDescription').value = habit?.description || ''; $('#dialogTitle').textContent = habit ? 'Изменить привычку' : 'Новая привычка'; showMessage('#habitMessage', ''); $('#habitDialog').showModal(); $('#habitName').focus(); }
$('#addHabitBtn').addEventListener('click', () => openHabitDialog()); $('#emptyAddBtn').addEventListener('click', () => openHabitDialog());
$('#closeDialog').addEventListener('click', () => $('#habitDialog').close()); $('#cancelDialog').addEventListener('click', () => $('#habitDialog').close());
$('#habitForm').addEventListener('submit', async event => { event.preventDefault(); const id = $('#habitId').value; const payload = { name: $('#habitName').value.trim(), description: $('#habitDescription').value.trim() }; const save = $('#saveHabit'); save.disabled = true; save.textContent = 'Сохраняем…';
  try { await request(id ? `/habits/${id}` : '/habits', { method: id ? 'PATCH' : 'POST', body: JSON.stringify(payload) }); $('#habitDialog').close(); await loadDashboard(); toast(id ? 'Изменения сохранены' : 'Привычка добавлена'); }
  catch (error) { showMessage('#habitMessage', error.message); }
  finally { save.disabled = false; save.textContent = 'Сохранить'; }
});
async function archiveHabit(habit) { try { await request(`/habits/${habit.id}`, { method: 'PATCH', body: JSON.stringify({ archived: !habit.archived }) }); await loadDashboard(); toast(habit.archived ? 'Привычка возвращена' : 'Привычка перенесена в архив'); } catch (error) { toast(error.message); } }
async function deleteHabit(id) { if (!confirm('Удалить привычку вместе со всей историей отметок?')) return; try { await request(`/habits/${id}`, { method: 'DELETE' }); await loadDashboard(); toast('Привычка удалена'); } catch (error) { toast(error.message); } }
$('#archiveToggle').addEventListener('click', () => { state.archived = !state.archived; loadDashboard(); });
if (state.token) enterApp(); else setAuthMode('login');
