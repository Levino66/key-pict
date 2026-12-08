#!/usr/bin/env node
/**
 * E2E-проверка приложения «Ключ-Кадр» (site/index.html) в реальном браузере Chromium.
 *
 * Что проверяется (сценарий реального пользователя):
 *   1. Загрузка: страница стартует без ошибок JS, банк карточек инициализирован, статистика сходится с сеткой.
 *   2. Поиск: живой счётчик совпадений по фразе «МЯЧ» (регистр и «ё» нормализуются), сетка после «Показать» равна счётчику.
 *   3. Тема: фильтр «ОБЖ» + фраза даёт ровно ожидаемую выборку.
 *   4. Тренировка: старт мини-теста, прохождение до экрана итогов, счётчик тренировок растёт.
 *   5. Добавление карточки: форма редактора сохраняет новую карточку, и она сразу находится поиском.
 *   6. Структура данных: банк в localStorage валиден по схеме карточки.
 *   7. Чистота консоли: ни одной ошибки console/pageerror за весь прогон.
 *
 * Использование:
 *   node tests/e2e.js [url-или-путь] [--json report.json]
 * Выход: 0 — все проверки прошли; 1 — есть падения (CI покраснеет).
 */
'use strict';

const path = require('path');
const fs = require('fs');
const { chromium } = require('playwright-core');

const TARGET_DEFAULT = 'file://' + path.resolve(__dirname, '..', 'site', 'index.html');

let passed = 0, failed = 0;
const results = [];

async function step(name, fn) {
  try {
    await fn();
    passed++;
    results.push({ name, status: 'PASS' });
    console.log('  PASS  ' + name);
  } catch (e) {
    failed++;
    const msg = String((e && e.message) || e);
    results.push({ name, status: 'FAIL', error: msg });
    console.error('  FAIL  ' + name + '\n        ' + msg.split('\n')[0]);
  }
}

function assert(cond, msg) { if (!cond) throw new Error(msg); }

(async () => {
  const args = process.argv.slice(2);
  const jsonIdx = args.indexOf('--json');
  const jsonOut = jsonIdx >= 0 ? args[jsonIdx + 1] : null;
  const target = args.find(a => !a.startsWith('--') && a !== jsonOut) || TARGET_DEFAULT;

  console.log('[e2e] Инструмент: playwright-core + Chromium (headless)');
  console.log('[e2e] Цель: ' + target);

  const browser = await chromium.launch();
  const page = await browser.newPage();
  const consoleErrors = [];
  page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()); });
  page.on('pageerror', e => consoleErrors.push('pageerror: ' + e.message));

  await page.goto(target);
  await page.waitForLoadState('domcontentloaded');
  await page.waitForTimeout(400); // анимации появления карточек (stagger)

  await step('Загрузка: карточки отрисованы, статистика #stCards == число карточек в сетке', async () => {
    assert((await page.title()).includes('Ключ-Кадр'), 'неожиданный <title>');
    const n = await page.locator('#grid .card').count();
    assert(n > 0, 'сетка пуста после загрузки (ожидаются демо-карточки)');
    const st = parseInt(await page.textContent('#stCards'), 10);
    assert(st === n, 'статистика говорит "' + st + '", в сетке "' + n + '"');
  });

  await step('Поиск: запрос "МЯЧ" даёт >0 совпадений без учёта регистра; сетка == счётчик', async () => {
    await page.fill('#q', 'МЯЧ');
    await page.waitForTimeout(200);
    const live = parseInt(await page.textContent('#matchNum'), 10);
    assert(live > 0, 'поиск "МЯЧ" вернул 0 — сломана нормализация регистра/ё');
    await page.click('#showBtn');
    await page.waitForTimeout(500); // возможен skeleton-таймер ~280 мс
    const cards = await page.locator('#grid .card').count();
    assert(cards === live, 'счётчик: ' + live + ', карточек в сетке: ' + cards);
  });

  await step('Тема: фильтр ОБЖ + "огнетушитель" -> ровно 1 карточка', async () => {
    await page.click('#topicSeg [data-topic="obzh"]');
    await page.fill('#q', 'огнетушитель');
    await page.waitForTimeout(200);
    const live = parseInt(await page.textContent('#matchNum'), 10);
    assert(live === 1, 'ожидалась 1 карточка ОБЖ по фразе, получено ' + live);
    await page.click('#showBtn');
    await page.waitForTimeout(500);
    assert((await page.locator('#grid .card').count()) === 1, 'сетка не совпала с фильтром темы');
    await page.click('#topicSeg [data-topic="all"]');
    await page.fill('#q', '');
    await page.waitForTimeout(200);
  });

  await step('Тренировка: старт, автопрогон всех вопросов, экран итогов, счётчик тренировок вырос', async () => {
    const before = parseInt(await page.textContent('#stTrain'), 10);
    await page.evaluate(() => document.querySelector('#quiz').scrollIntoView());
    await page.click('[data-action="quiz-start"]');
    await page.waitForSelector('#quizRoot .qz-run-head', { timeout: 5000 });

    for (let guard = 0; guard < 40; guard++) {
      if (await page.locator('.qz-done').count()) break;
      const answered = await page.locator('#quizRoot .qz-feedback').count();
      if (!answered) {
        // Ответить на текущий вопрос через внутреннюю логику страницы:
        // читаем тип и правильные ответы из DOM-состояния невозможно — используем клавиатуру приложения:
        // single: клик по варианту сразу завершает проверку; multi/gap/table: отметить + проверить.
        const kind = await page.evaluate(() => {
          const el = document.querySelector('#quizRoot .qz-badges .pill[class*="ty-"]');
          return el ? el.className.match(/ty-(\w+)/)[1] : '';
        });
        if (kind === 'single') {
          await page.locator('#quizRoot [data-action="quiz-opt"]').first().click();
        } else if (kind === 'multi') {
          // отмечаем все варианты, затем «Проверить» — даже неверный ответ корректно завершает вопрос
          const opts = page.locator('#quizRoot [data-action="quiz-opt"]');
          const c = await opts.count();
          for (let i = 0; i < c; i++) await opts.nth(i).click();
          await page.click('#quizCheck');
        } else if (kind === 'gap') {
          await page.fill('#gapInput', 'x');
          await page.click('#quizCheck');
        } else if (kind === 'table') {
          // связываем каждую левую ячейку с первой правой (детерминированно), затем проверка
          const lefts = page.locator('#quizRoot [data-action="tl"]');
          const rights = page.locator('#quizRoot [data-action="tr"]');
          const lc = await lefts.count();
          for (let i = 0; i < lc; i++) {
            await lefts.nth(i).click();
            const r = page.locator('#quizRoot [data-action="tr"]:not([disabled])');
            if (await r.count()) await r.first().click();
          }
          await page.click('#quizCheck').catch(() => {});
        }
        await page.waitForTimeout(150);
        continue;
      }
      await page.click('[data-action="quiz-next"]').catch(() => {});
      await page.waitForTimeout(150);
    }
    await page.waitForSelector('.qz-done', { timeout: 8000 });
    const after = parseInt(await page.textContent('#stTrain'), 10);
    assert(after === before + 1, 'счётчик тренировок: было ' + before + ', стало ' + after);
    assert((await page.locator('#ringFg').count()) === 1, 'на экране итогов нет кольца результата');
  });

  await step('Добавление карточки: форма -> банк -> найдена поиском "ci-проверка"', async () => {
    await page.click('#addBtn');
    await page.waitForSelector('#modal #fKey', { timeout: 5000 });
    await page.fill('#modal #fKey', 'ci-проверка');
    await page.fill('#modal #fQ', 'Как называется карточка, созданная CI?');
    await page.fill('#modal #fTags', 'автотест ci');
    await page.click('#modal button[type="submit"]');
    await page.waitForTimeout(400);
    await page.fill('#q', 'ci-проверка');
    await page.waitForTimeout(200);
    const live = parseInt(await page.textContent('#matchNum'), 10);
    assert(live === 1, 'новая карточка не найдена (совпадений: ' + live + ')');
  });

  await step('Структура данных: банк в localStorage валиден по схеме карточки', async () => {
    const data = await page.evaluate(() => {
      const raw = localStorage.getItem('kk.records.v1');
      if (!raw) return null;
      const arr = JSON.parse(raw);
      return Array.isArray(arr) ? arr : null;
    });
    assert(data && data.length > 0, 'localStorage kk.records.v1 пуст или не массив');
    const bad = data.filter(r => typeof r.key !== 'string' || !r.key.trim()
      || !['pe', 'obzh'].includes(r.topic)
      || !['single', 'multi', 'gap', 'table'].includes(r.type)
      || typeof r.question !== 'string');
    assert(bad.length === 0, 'карточек с битой структурой: ' + bad.length);
  });

  await step('Консоль чиста: 0 ошибок JavaScript/страницы за весь прогон', async () => {
    assert(consoleErrors.length === 0, 'ошибки: ' + consoleErrors.slice(0, 5).join(' | '));
  });

  await browser.close();

  console.log('\n[e2e] Итог: ' + passed + ' PASS, ' + failed + ' FAIL');
  if (jsonOut) {
    fs.writeFileSync(jsonOut, JSON.stringify({
      tool: 'playwright-core + chromium headless', target, passed, failed, results,
      finishedAt: new Date().toISOString(),
    }, null, 2));
    console.log('[e2e] JSON-отчёт: ' + jsonOut);
  }
  process.exit(failed > 0 ? 1 : 0);
})().catch(e => { console.error('[e2e] Авария:', e); process.exit(1); });
