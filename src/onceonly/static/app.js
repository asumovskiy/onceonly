import {count, describe, getData, preview, reserve, results, scenarios, sendBatch, start} from './lab.js';
import {clearTrace, drawTrace, highlightAttempt, timeSpent} from './trace.js';

const $ = id => document.getElementById(id);
const settings = $('settings');
const shortTime = new Intl.DateTimeFormat('ru-RU', {
  day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
});
let active = null;
let selected = null;
let busy = false;
let toastTimer;
let historyVersion = 0;
const compared = new Map();

function el(name, text, className) {
  const node = document.createElement(name);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', `/icons.svg#${name}`);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}

function makeButton(text, style, action) {
  const button = el('button', text, style);
  button.type = 'button';
  button.addEventListener('click', action);
  return button;
}

function cell(tr, content, className) {
  const td = el('td', undefined, className);
  td.append(content);
  tr.append(td);
}

function notice(text) {
  clearTimeout(toastTimer);
  $('toast').textContent = text;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 3200);
}

function connection(online) {
  $('connection').textContent = online ? 'API доступен' : 'Нет связи';
  $('connection').className = `connection ${online ? 'online' : 'offline'}`;
}

function displayError(error) {
  $('error').hidden = !error;
  if (!error) return;
  if (error instanceof TypeError) {
    connection(false);
    $('error').textContent = 'Нет ответа от локального сервера. Проверьте, запущен ли OnceOnly, и обновите страницу.';
  } else {
    $('error').textContent = error.message;
  }
}

function phase(text, mode = '') {
  $('phase').textContent = text;
  $('phase').className = `phase ${mode}`;
}

function controls(locked) {
  busy = locked;
  for (const id of ['options', 'run', 'retry', 'update-history']) $(id).disabled = locked;
  for (const id of ['export', 'filter', 'reload']) $(id).disabled = locked || !active;
  $('lab').setAttribute('aria-busy', String(locked));
  $('run').querySelector('span').textContent = locked ? 'Выполняется' : 'Запустить тест';
  $('compare').disabled = locked || compared.size !== 2;
  updateSteppers();
}

function spec() {
  const form = settings.elements;
  return {
    scenario: form.scenario.value,
    planned: Number(form.planned.value),
    quantity: form.quantity.valueAsNumber,
    stock: form.stock.valueAsNumber,
  };
}

function updateSteppers() {
  for (const input of settings.querySelectorAll('input[type=number]')) {
    input.previousElementSibling.disabled = input.valueAsNumber <= Number(input.min);
    input.nextElementSibling.disabled = input.valueAsNumber >= Number(input.max);
  }
}

function showSettings(run) {
  settings.elements.scenario.value = run.scenario;
  settings.elements.planned.value = [2, 5, 10, 20, 50].includes(run.planned) ? run.planned : 20;
  $('quantity').value = run.quantity;
  $('stock').value = run.stock;
  updateSteppers();
}

function metrics(run) {
  $('requests').textContent = count(run.total, 'запрос', 'запроса', 'запросов');
  $('keys').textContent = count(run.keys, 'ключ', 'ключа', 'ключей');
  $('reservations').textContent = count(run.created, 'резерв', 'резерва', 'резервов');
  $('remaining').replaceChildren(String(run.stock), icon('arrow'), String(run.remaining));
  $('replays').textContent = run.replayed;
  $('conflicts').textContent = run.conflicts;
  $('rejected').textContent = run.unavailable;
  $('total').textContent = run.total;
}

function prepare() {
  if (busy) return;
  active = null;
  const config = spec();
  controls(false);
  phase('Готов к запуску');
  clearTrace(preview(config));
  $('requests').textContent = count(config.planned, 'запрос', 'запроса', 'запросов');
  $('keys').textContent = config.scenario === 'unique' ? 'Разные ключи' : 'Один ключ';
  $('reservations').textContent = Number.isFinite(config.quantity) ? `По ${config.quantity} шт.` : '';
  $('remaining').textContent = `${Number.isFinite(config.stock) ? config.stock : '?'} шт.`;
  for (const id of ['replays', 'conflicts', 'rejected']) $(id).textContent = '0';
  $('total').textContent = '0';
  $('filter').value = 'all';
  $('rows').replaceChildren();
  $('explanation').hidden = true;
  $('empty').textContent = 'После запуска здесь появятся запросы и ответы сервера.';
  $('empty').hidden = false;
  $('journal-wrap').scrollTop = 0;
  displayError(null);
}

function outcome(attempt) {
  const [name, symbol] = results[attempt.outcome];
  const tag = el('span', name, `outcome ${attempt.outcome}`);
  tag.prepend(icon(symbol));
  if (attempt.delay_ms) {
    tag.append(icon('timeout'));
    tag.title = `Задержка ответа: ${attempt.delay_ms} мс`;
  }
  return tag;
}

function journal() {
  if (!active) return;
  const filter = $('filter').value;
  const current = $('bars').querySelector('[aria-current]')?.dataset.number;
  const attempts = active.attempts.filter(a => filter === 'all' || a.outcome === filter ||
    (filter === 'delayed' && a.delay_ms));
  const rows = document.createDocumentFragment();
  for (const a of attempts) {
    const tr = el('tr');
    tr.dataset.number = a.number;
    if (String(a.number) === current) tr.setAttribute('aria-current', 'true');
    tr.addEventListener('pointerenter', () => highlightAttempt(a.number));
    tr.addEventListener('focusin', () => highlightAttempt(a.number));
    const open = () => showAttempt(a);
    tr.addEventListener('click', event => { if (!event.target.closest('button')) open(); });
    const key = makeButton(a.key, 'key', open);
    key.title = a.key;
    key.setAttribute('aria-label', `Запрос №${a.number}: ${a.key}`);
    cell(tr, String(a.number).padStart(2, '0'));
    cell(tr, key);
    cell(tr, a.quantity, 'optional');
    cell(tr, outcome(a));
    cell(tr, a.status, `code ${a.status === 201 ? 'ok' : 'rejected'}`);
    cell(tr, a.remaining, 'balance');
    cell(tr, timeSpent(a), 'timing');
    cell(tr, icon('angle'));
    rows.append(tr);
  }
  $('rows').replaceChildren(rows);
  $('total').textContent = filter === 'all' ? active.total : `${attempts.length} / ${active.total}`;
  $('empty').hidden = attempts.length !== 0;
  $('empty').textContent = active.total ? 'Нет запросов с таким результатом.' : 'В журнале пока нет записей.';
  $('journal-wrap').scrollTop = 0;
}

function showRun(run) {
  active = run;
  showSettings(run);
  connection(true);
  const complete = run.total >= run.planned;
  phase(complete ? 'Тест завершён' : `${run.total} из ${run.planned} записано`, complete ? 'done' : 'partial');
  metrics(run);
  $('rows').replaceChildren();
  drawTrace(run.attempts, showAttempt);
  $('explanation').textContent = describe(run);
  $('explanation').hidden = !$('explanation').textContent;
  for (const type of ['csv', 'json']) $(type).href = `/api/runs/${run.id}/export?format=${type}`;
  journal();
}

async function loadRun(id, resetFilter = true) {
  if (busy) return;
  displayError(null);
  controls(true);
  try {
    const run = await getData(`/api/runs/${id}`);
    if (resetFilter) $('filter').value = 'all';
    showRun(run);
    if (location.hash === '#history') location.hash = 'lab';
  } catch (error) {
    displayError(error);
  } finally {
    controls(false);
  }
}

async function launch(event) {
  event.preventDefault();
  if (busy) return;
  const config = spec();
  controls(true);
  displayError(null);
  phase('Создаём склад', 'running');
  let run;
  try {
    run = await start(config);
    active = null;
    clearTrace('Ожидание записей из журнала SQLite…');
    $('empty').hidden = false;
    $('empty').textContent = 'Ждём ответы API…';
    $('filter').value = 'all';
    $('rows').replaceChildren();
    $('explanation').hidden = true;
    metrics(run);
    const status = n => phase(`${n} из ${run.planned}`, 'running');
    status(0);
    const timedOut = await sendBatch(run, status);
    showRun(await getData(`/api/runs/${run.id}`));
    if (timedOut) notice('Клиент прервал ожидание первого ответа и отправил повтор.');
    if (window.matchMedia('(max-width: 1000px)').matches && location.hash !== '#history') {
      $('diagram').scrollIntoView({block: 'start'});
    }
  } catch (error) {
    phase('Запуск прерван', 'partial');
    if (run) {
      try { showRun(await getData(`/api/runs/${run.id}`)); }
      catch {
        clearTrace('Не удалось загрузить журнал.');
        $('empty').textContent = 'Результат можно проверить в истории после подключения.';
      }
    }
    displayError(error);
  } finally {
    controls(false);
    if (location.hash === '#history') loadHistory();
  }
}

function codeBlock(title, value) {
  const line = el('div', undefined, 'split');
  const copy = makeButton('Копировать', 'copy', async () => {
    try {
      await navigator.clipboard.writeText(value);
      copy.textContent = 'Скопировано';
    } catch {
      copy.textContent = 'Выделите текст вручную';
    }
  });
  copy.prepend(icon('copy'));
  line.append(el('h3', title), copy);
  $('detail').append(line, el('pre', value));
}

function showAttempt(a, back = null) {
  if (busy) return;
  selected = a;
  $('drawer-title').textContent = `Запрос №${a.number}`;
  const detail = $('detail');
  const facts = el('div', undefined, 'facts');
  for (const [label, value] of [['Количество', a.quantity], ['Остаток', a.remaining], ['Решение', timeSpent(a)]]) {
    const field = el('span', label);
    field.append(el('b', value));
    facts.append(field);
  }
  detail.replaceChildren(outcome(a), facts);
  const notes = {
    created: 'Сервер создал резерв и сохранил ответ в одной транзакции.',
    replayed: 'Сервер вернул сохранённый ответ. Поле remaining в нём показывает остаток при первом обращении с этим ключом.',
    conflict: 'Для этого ключа уже записано другое количество. Новый резерв не создан.',
    unavailable: 'Остаток меньше запрошенного количества. Сервер запомнил этот отказ.',
  };
  detail.append(el('p', notes[a.outcome]));
  if (a.outcome === 'replayed' && a.remaining !== a.response.remaining) {
    detail.append(el('p', `На складе осталось ${a.remaining} шт. В сохранённом ответе указано ${a.response.remaining} шт. на момент первого решения.`));
  }
  const original = active.attempts.find(row => row.key === a.key);
  if (back) {
    detail.append(makeButton(`Вернуться к запросу №${back.number}`, 'inline-link', () => showAttempt(back)));
  } else if (original.number !== a.number) {
    detail.append(makeButton(`Открыть исходный запрос №${original.number}`, 'inline-link', () => showAttempt(original, a)));
  }
  if (a.delay_ms) detail.append(el('p', `Ответ задержан на ${a.delay_ms} мс после записи в базу.`));
  const request = `POST /api/runs/${active.id}/reservations\nContent-Type: application/json\nIdempotency-Key: ${a.key}\n\n${JSON.stringify({quantity: a.quantity})}`;
  const response = `HTTP ${a.status}\nIdempotency-Replayed: ${a.outcome === 'replayed'}\nX-Attempt-Number: ${a.number}\n\n${JSON.stringify(a.response, null, 2)}`;
  codeBlock('Запрос', request);
  codeBlock('Ответ сервера', response);
  $('retry').disabled = active.total >= 200;
  if (active.total >= 200) detail.append(el('p', 'Журнал заполнен. Запустите новый тест.'));
  if (!$('drawer').open) $('drawer').showModal();
  else $('drawer').querySelector('.dismiss').focus();
  detail.scrollTop = 0;
}

async function retry() {
  if (busy || !selected || !active) return;
  controls(true);
  const id = active.id;
  try {
    const number = await reserve(id, selected.key, selected.quantity);
    const run = await getData(`/api/runs/${id}`);
    $('filter').value = 'all';
    showRun(run);
    $('drawer').close();
    const attempt = run.attempts.find(row => row.number === number);
    notice(`Запрос №${number}: ${results[attempt.outcome][0].toLowerCase()}. Остаток: ${run.remaining}.`);
    $('journal-wrap').scrollTop = $('journal-wrap').scrollHeight;
    $('rows').children[number - 1]?.querySelector('button').focus({preventScroll: true});
  } catch (error) {
    $('drawer').close();
    displayError(error);
  } finally {
    controls(false);
  }
}

function historyRow(run) {
  const tr = el('tr');
  const date = shortTime.format(new Date(run.started_at));
  const check = el('input');
  check.type = 'checkbox';
  check.setAttribute('aria-label', `Сравнить: ${scenarios[run.scenario]}, ${date}`);
  check.onchange = () => {
    if (check.checked) compared.set(run.id, run);
    else compared.delete(run.id);
    for (const box of $('history-rows').querySelectorAll('input')) {
      box.disabled = !box.checked && compared.size >= 2;
    }
    $('compare').disabled = busy || compared.size !== 2;
  };
  const open = () => loadRun(run.id);
  tr.onclick = event => { if (!event.target.closest('button, input, td:first-child')) open(); };
  cell(tr, check);
  cell(tr, date);
  cell(tr, makeButton(scenarios[run.scenario], '', open));
  cell(tr, run.total < run.planned ? `${run.total} / ${run.planned}` : run.total);
  cell(tr, run.keys, 'optional');
  cell(tr, el('strong', run.created));
  cell(tr, `${run.stock} → ${run.remaining}`, 'balance');
  cell(tr, icon('angle'));
  return tr;
}

async function loadHistory() {
  const version = ++historyVersion;
  displayError(null);
  compared.clear();
  $('compare').disabled = true;
  $('history-rows').replaceChildren();
  try {
    const runs = await getData('/api/runs');
    if (version !== historyVersion) return;
    connection(true);
    $('history-rows').replaceChildren(...runs.map(historyRow));
    $('empty-history').hidden = runs.length !== 0;
  } catch (error) {
    displayError(error);
  }
}

function compare() {
  const runs = [...compared.values()];
  if (runs.length !== 2) return;
  const table = el('table');
  const header = el('tr');
  header.append(el('th', 'Показатель'), ...runs.map(r => el('th', scenarios[r.scenario])));
  table.append(header);
  const values = {
    'Время': r => shortTime.format(new Date(r.started_at)),
    'Запросы': r => r.total, 'Ключи': r => r.keys, 'Резервы': r => r.created,
    'Повторы': r => r.replayed, 'Конфликты': r => r.conflicts, 'Нет товара': r => r.unavailable,
    'Начальный запас': r => r.stock, 'В резерве, шт.': r => r.stock - r.remaining,
    'Остаток': r => r.remaining,
  };
  for (const [label, value] of Object.entries(values)) {
    const row = el('tr');
    cell(row, label);
    for (const run of runs) cell(row, value(run));
    table.append(row);
  }
  $('compared').replaceChildren(table);
  $('comparison').showModal();
}

function navigate() {
  const history = location.hash === '#history';
  $('history').hidden = !history;
  $('lab').hidden = history;
  for (const a of document.querySelectorAll('nav a')) {
    if (a.hash === (history ? '#history' : '#lab')) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  if (history) loadHistory();
  window.scrollTo(0, 0);
}

function menu(open) {
  $('downloads').hidden = !open;
  $('export').setAttribute('aria-expanded', String(open));
}

document.addEventListener('click', event => {
  if (event.target.closest('#export')) menu($('downloads').hidden);
  else menu(false);
});
document.addEventListener('keydown', event => { if (event.key === 'Escape') menu(false); });
document.addEventListener('focusin', event => { if (!event.target.closest('.export')) menu(false); });
for (const button of document.querySelectorAll('.dismiss')) {
  button.onclick = () => button.closest('dialog').close();
}
for (const dialog of document.querySelectorAll('dialog')) {
  dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
}
for (const button of document.querySelectorAll('[data-step]')) {
  button.onclick = () => {
    const input = button.parentElement.querySelector('input');
    input.stepUp(Number(button.dataset.step));
    prepare();
  };
}
settings.oninput = event => {
  if (event.target.name === 'scenario') {
    settings.elements.planned.value = ['timeout', 'conflict'].includes(event.target.value) ? 2 : 20;
  }
  prepare();
};
settings.onreset = () => queueMicrotask(prepare);
settings.onsubmit = launch;
$('help').onclick = () => $('guide').showModal();
$('retry').onclick = retry;
$('reload').onclick = () => { if (active) loadRun(active.id, false); };
$('update-history').onclick = loadHistory;
$('compare').onclick = compare;
$('filter').onchange = journal;
window.addEventListener('hashchange', navigate);

async function init() {
  controls(true);
  try {
    const [latest] = await getData('/api/runs?limit=1');
    connection(true);
    if (latest) showRun(await getData(`/api/runs/${latest.id}`));
    else {
      controls(false);
      prepare();
    }
  } catch (error) {
    controls(false);
    prepare();
    displayError(error);
  } finally {
    controls(false);
    navigate();
  }
}

init();
