export const scenarios = {
  parallel: 'Параллельные запросы',
  timeout: 'Потеря ответа',
  conflict: 'Конфликт данных',
  unique: 'Разные ключи',
};

export const results = {
  created: ['Резерв создан', 'success'],
  replayed: ['Повтор', 'loop'],
  conflict: ['Конфликт', 'alert'],
  unavailable: ['Нет товара', 'block'],
};

const messages = {
  404: 'Тест не найден. Обновите историю.',
  422: 'Проверьте параметры запроса.',
  429: 'В этом журнале уже 200 запросов. Запустите новый тест.',
  503: 'Склад занят. Повторите запрос через секунду.',
};

export async function getData(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error(messages[response.status] || `Ошибка API: ${response.status}`);
  return response.json();
}

export function start(spec) {
  return getData('/api/runs', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(spec),
  });
}

export async function reserve(id, key, quantity, signal) {
  const response = await fetch(`/api/runs/${id}/reservations`, {
    method: 'POST',
    signal,
    headers: {'Content-Type': 'application/json', 'Idempotency-Key': key},
    body: JSON.stringify({quantity}),
  });
  // A 409 is a business decision. It has a journal entry just like a 201.
  if (![201, 409].includes(response.status)) {
    throw new Error(messages[response.status] || `Ошибка API: ${response.status}`);
  }
  await response.json();
  return Number(response.headers.get('X-Attempt-Number'));
}

async function withTimeout(run, key) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 350);
  try {
    await reserve(run.id, key, run.quantity, controller.signal);
    return false;
  } catch (error) {
    if (error.name !== 'AbortError') throw error;
    return true;
  } finally {
    clearTimeout(timer);
  }
}

export async function sendBatch(run, onProgress) {
  const base = `ord-${run.id.slice(0, 6)}`;
  let sent = 0;
  let timedOut = false;
  let quantity = run.quantity;
  if (run.scenario === 'timeout') {
    timedOut = await withTimeout(run, base);
    onProgress(++sent);
  } else if (run.scenario === 'conflict') {
    await reserve(run.id, base, quantity);
    quantity = quantity === 100 ? 99 : quantity + 1;
    onProgress(++sent);
  }
  const jobs = Array.from({length: run.planned - sent}, (_, index) => {
    const key = run.scenario === 'unique' ? `${base}-${index + 1}` : base;
    return reserve(run.id, key, quantity).then(() => onProgress(++sent));
  });
  // Wait for the entire batch even if one HTTP request fails, then read the committed rows.
  const responses = await Promise.allSettled(jobs);
  const failed = responses.find(r => r.status === 'rejected');
  if (failed) throw failed.reason;
  return timedOut;
}

const plural = new Intl.PluralRules('ru');
export function count(value, one, few, many) {
  return `${value} ${{one, few, many}[plural.select(value)] || many}`;
}

export function describe(run) {
  const explanation = [];
  if (run.scenario === 'timeout' && run.total) {
    explanation.push('Сервер записал результат до задержки ответа на 1,2 с. Тайм-аут клиента в этом тесте составляет 350 мс. Повтор с тем же ключом получает прежний ответ.');
  }
  if (run.conflicts) {
    explanation.push('Количество изменилось, ключ остался прежним. Сервер вернул 409 и сохранил исходное решение.');
  }
  if (run.scenario === 'unique' && run.keys > 1) {
    explanation.push('Для каждого нового ключа сервер проверил остаток и принял отдельное решение.');
  }
  if (run.unavailable) {
    explanation.push('Запаса не хватило. Отказ тоже сохраняется и возвращается при повторе.');
  }
  return explanation.join(' ');
}

export function preview(spec) {
  switch (spec.scenario) {
    case 'timeout':
      return 'Сервер задержит первый ответ на 1,2 с после записи в базу. Через 350 мс браузер прекратит ожидание и повторит запрос с тем же ключом.';
    case 'conflict':
      return 'После первого запроса количество изменится, а ключ останется прежним. Проверьте, как сервер обработает такое расхождение.';
    case 'unique':
      return 'Все запросы получат разные ключи. Сравните результат с параллельными запросами на одном ключе.';
    default:
      return 'Браузер отправит запросы с одним ключом и одинаковым количеством товара. Откройте строки журнала, чтобы сравнить ответы.';
  }
}
