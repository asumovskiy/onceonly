import {results} from './lab.js';

const bars = document.getElementById('bars');
const reading = document.getElementById('reading');
const plan = document.getElementById('plan');
const decimal = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 3});

export function timeSpent(attempt) {
  return `${decimal.format(attempt.elapsed_us / 1000)} мс`;
}

export function clearTrace(message) {
  document.getElementById('trace-title').textContent = 'План теста';
  bars.replaceChildren();
  reading.replaceChildren();
  document.getElementById('trace').hidden = true;
  plan.hidden = false;
  plan.textContent = message;
}

function reveal(container, button) {
  const box = container.getBoundingClientRect();
  const item = button.getBoundingClientRect();
  if (item.left < box.left) container.scrollLeft += item.left - box.left;
  else if (item.right > box.right) container.scrollLeft += item.right - box.right;
}

export function highlightAttempt(number) {
  const item = bars.querySelector(`[data-number="${number}"]`);
  if (item && !bars.contains(document.activeElement)) {
    select(item);
    reveal(bars, item);
  }
}

function select(button, follow = false) {
  const previous = bars.querySelector('[aria-current]');
  if (previous === button && !follow) return;
  if (previous) {
    previous.removeAttribute('aria-current');
    previous.tabIndex = -1;
  }
  button.tabIndex = 0;
  button.setAttribute('aria-current', 'true');
  reading.textContent = button.getAttribute('aria-label');
  const rows = document.getElementById('rows');
  rows.querySelector('[aria-current]')?.removeAttribute('aria-current');
  const row = rows.querySelector(`[data-number="${button.dataset.number}"]`);
  if (!row) return;
  row.setAttribute('aria-current', 'true');
  if (follow) {
    const viewport = document.getElementById('journal-wrap');
    const header = viewport.querySelector('thead');
    const top = row.getBoundingClientRect().top - viewport.getBoundingClientRect().top;
    const bottom = top + row.offsetHeight;
    if (top < header.offsetHeight) viewport.scrollTop += top - header.offsetHeight;
    else if (bottom > viewport.clientHeight) viewport.scrollTop += bottom - viewport.clientHeight;
  }
}

// Keep the chosen attempt visible when the chart shrinks on rotation.
new ResizeObserver(() => {
  const selected = bars.querySelector('[aria-current]');
  if (!selected || !bars.clientWidth) return;
  reveal(bars, selected);
}).observe(bars);

// One Tab stop for the whole journal, including runs with 200 attempts.
bars.addEventListener('keydown', event => {
  const current = event.target;
  const moves = {
    ArrowLeft: current.previousElementSibling,
    ArrowRight: current.nextElementSibling,
    Home: bars.firstElementChild,
    End: bars.lastElementChild,
  };
  if (!Object.hasOwn(moves, event.key)) return;
  event.preventDefault();
  moves[event.key]?.focus();
});

export function drawTrace(attempts, open) {
  if (!attempts.length) {
    clearTrace('В этом запуске ещё нет записанных решений.');
    return;
  }
  plan.hidden = true;
  document.getElementById('trace-title').textContent = 'Время решения';
  document.getElementById('trace').hidden = false;
  const peak = attempts.reduce((a, b) => a.elapsed_us > b.elapsed_us ? a : b);
  document.getElementById('peak').textContent = timeSpent(peak);
  const trace = document.createDocumentFragment();
  const first = new Map();
  for (const a of attempts) {
    if (!first.has(a.key)) first.set(a.key, a.number);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = a.outcome;
    button.dataset.number = a.number;
    button.tabIndex = -1;
    const original = first.get(a.key);
    const result = a.outcome === 'replayed' ? `Повтор запроса №${original}` : results[a.outcome][0];
    const label = `№${a.number} · ${result} · HTTP ${a.status} · ${timeSpent(a)}`;
    button.setAttribute('aria-label', label);
    const bar = document.createElement('span');
    bar.style.height = `${100 * a.elapsed_us / (peak.elapsed_us || 1)}%`;
    button.append(bar, String(a.number));
    button.addEventListener('focus', () => select(button, true));
    button.addEventListener('pointerenter', () => {
      if (!bars.contains(document.activeElement)) select(button, true);
    });
    button.addEventListener('click', () => {
      select(button, true);
      open(a);
    });
    trace.append(button);
  }
  bars.replaceChildren(trace);
  bars.scrollLeft = 0;
  select(bars.firstElementChild);
}
