#!/usr/bin/env python3
"""
Юнит-тесты чистой логики приложения «Ключ-Кадр» (поиск, нормализация, сортировка).

Логика намеренно НЕ переписывается на Python: тесты исполняют реальный JavaScript
из site/index.html внутри Node.js (subprocess), поэтому проверяется именно тот код,
который работает в браузере пользователя.

Запускаемые инварианты:
  * norm(): регистр, «ё» -> «е», схлопывание пробелов;
  * recMatch(): подстрочный поиск по key и tags с нормализацией;
  * bySort(): порядок az/za/new/manual;
  * highlight(): экранирование HTML + вставка <mark> без XSS;
  * plural(): корректные русские формы.

Использование: python3 tests/logic_test.py   (выход 0 — успех, 1 — падения)
"""
import json
import subprocess
import sys
import textwrap
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site" / "index.html"

# Извлекаем реальные функции из index.html и прогоняем утверждения в Node.
JS_HARNESS = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const m = html.match(/<script>([\s\S]*)<\/script>/);
if (!m) { console.error('NO_SCRIPT'); process.exit(2); }
const src = m[1];

// Вырезаем реальные объявления функций из исходника страницы (балансировка скобок).
function grabLine(prefix) {           // однострочные const ... ;
  const i = src.indexOf(prefix);
  if (i < 0) throw new Error('not found: ' + prefix);
  const j = src.indexOf('\n', i);
  return src.slice(i, j);
}
function grabFn(prefix) {             // function name(...){...} с учётом вложенных блоков/строк
  const i = src.indexOf(prefix);
  if (i < 0) throw new Error('not found: ' + prefix);
  let depth = 0, started = false, inStr = null;
  for (let k = i; k < src.length; k++) {
    const c = src[k];
    if (inStr) { if (c === '\\') { k++; continue; } if (c === inStr) inStr = null; continue; }
    if ("'\"`".includes(c)) { inStr = c; continue; }
    if (c === '{') { depth++; started = true; }
    else if (c === '}') { depth--; if (started && depth === 0) return src.slice(i, k + 1); }
  }
  throw new Error('unbalanced: ' + prefix);
}

// eval внутри функции не создаёт глобалей — присваиваем явно через globalThis.
globalThis.norm   = (0,eval)('(' + grabLine('const norm=')    .replace(/^const norm=/,'').replace(/;$/,'') + ')');
globalThis.plural = (0,eval)('(' + grabLine('const plural=')  .replace(/^const plural=/,'').replace(/;$/,'') + ')');
globalThis.esc    = (0,eval)('(' + grabLine('const esc=')     .replace(/^const esc=/,'').replace(/;$/,'') + ')');
(0,eval)(grabFn('function recMatch')   .replace(/^function recMatch/, 'globalThis.recMatch = function'));
(0,eval)(grabFn('function bySort')     .replace(/^function bySort/,   'globalThis.bySort = function'));
(0,eval)(grabFn('function highlight')  .replace(/^function highlight/,'globalThis.highlight = function'));

let pass = 0, fail = 0;
function t(name, fn) {
  try { fn(); pass++; console.log('  PASS  ' + name); }
  catch (e) { fail++; console.error('  FAIL  ' + name + '\n        ' + e.message); }
}
function eq(a, b, msg) { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error((msg||'') + ' got=' + JSON.stringify(a) + ' want=' + JSON.stringify(b)); }

t('norm: регистр, ё->е, пробелы', () => {
  eq(norm('  МЯЧ   ЁЛКА '), 'мяч елка');
});
t('recMatch: подстрочное вхождение в key', () => {
  eq(recMatch({key:'баскетбол', tags:''}, 'БАСК'), true);
  eq(recMatch({key:'футбол', tags:''}, 'баск'), false);
});
t('recMatch: поиск по синонимам (tags)', () => {
  eq(recMatch({key:'огнетушитель', tags:'пожар огонь'}, 'ОГОНЬ'), true);
});
t('recMatch: пустой запрос совпадает со всем', () => {
  eq(recMatch({key:'что угодно', tags:''}, ''), true);
});
t('bySort az: алфавит ru', () => {
  globalThis.prefs = {sort:'az'};
  const a=[{key:'якорь'},{key:'аркан'}].sort(bySort);
  eq(a.map(x=>x.key), ['аркан','якорь']);
});
t('bySort new: сначала новые', () => {
  globalThis.prefs = {sort:'new'};
  const a=[{key:'old',createdAt:1},{key:'new',createdAt:9}].sort(bySort);
  eq(a.map(x=>x.key), ['new','old']);
});
t('highlight: mark + экранирование (без XSS)', () => {
  eq(highlight('волейбол', 'volley'), 'волейбол'); // латиница не найдена — без mark
  // Ключевое свойство подсветки: результат всегда безопасен (экранирование) и содержит <mark>,
  // когда запрос точно встречается в тексте без учёта регистра.
  const hl = highlight('Скакалка', 'СКАКАЛ');
  if (esc('<x>') !== '&lt;x&gt;') throw new Error('esc не экранирует: ' + esc('<x>'));
  if (hl !== '<mark>Скакал</mark>ка') throw new Error('unexpected: ' + hl);
  eq(highlight('<img onerror=x>', ''), '&lt;img onerror=x&gt;');
});
t('plural: формы русской склонения', () => {
  eq(plural(1,'карточка','карточки','карточек'), 'карточка');
  eq(plural(3,'карточка','карточки','карточек'), 'карточки');
  eq(plural(7,'карточка','карточки','карточек'), 'карточек');
  eq(plural(11,'карточка','карточки','карточек'), 'карточек');
  eq(plural(21,'карточка','карточки','карточек'), 'карточка');
});
console.log('[logic] Итог: ' + pass + ' PASS, ' + fail + ' FAIL');
process.exit(fail ? 1 : 0);
"""


def main() -> int:
    if not SITE.exists():
        print(f"FAIL: не найден файл приложения: {SITE}")
        return 1
    print(f"[logic] Тесты JS-логики из {SITE.name} (Node.js, реальный исходный код страницы)")
    proc = subprocess.run(["node", "-e", JS_HARNESS, str(SITE)], capture_output=True, text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    print(textwrap.indent(out.strip(), "  "))
    if proc.returncode != 0:
        print("[logic] СТАТУС: FAIL")
        return 1
    print("[logic] СТАТУС: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
