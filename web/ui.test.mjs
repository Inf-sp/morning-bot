// node --test web/ui.test.mjs — слова сайта: есть на обоих языках и говорят, что делать дальше; без браузера
import assert from "node:assert/strict";
import { test } from "node:test";
import { WORDS } from "./public/ui.js";

const { en, ru } = WORDS;

test("слова есть на обоих языках: гость не увидит ни русского, ни пустого места", () => {
  const own = ["wait", "copy", "stay"], guest = ["demo", "own"]; // своего дня у гостя нет, а подписи демо — только в демо
  assert.deepEqual(Object.keys(ru).filter((key) => !(key in en)).sort(), own.sort());
  assert.deepEqual(Object.keys(en).filter((key) => !(key in ru)).sort(), guest.sort());
  for (const { offline, silent } of [en, ru]) for (const said of [offline, silent]) assert.equal(said.filter(Boolean).length, 2);
  assert.doesNotMatch([...en.offline, ...en.silent, en.again, en.none("fiets")].join(" "), /[а-яё]/i);
});

test("слово не нашлось: включённый фильтр назван, без него — как добавить слово", () => {
  assert.match(ru.none("fiets", "Глаголы"), /«Глаголы».*«Все»/);
  assert.match(ru.none("fiets"), /напиши боту: «добавь в словарь fiets»/);
  assert.match(en.none("fiets", "Verbs"), /Verbs.*All/);
});

test("ни у одной вещи нет рода: «ни разу» подходит и свитеру, и джинсам", () => {
  assert.equal(ru.never, "ни разу");
  assert.deepEqual([en.count(1), en.count(2), ru.count(1), ru.count(2)], ["1 word", "2 words", "1 слово", "2 слова"]);
});
