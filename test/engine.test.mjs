// Тесты обезличивания и расчётов приложения «Интенсивное наблюдение» (версия PRD 1.5).
// Код берётся прямо из index.html (от "use strict" до блока «препараты»: утилиты, клинический движок и шкалы).
// Запуск: node --test icu-observation/test/*.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const from = html.indexOf('"use strict";'), to = html.indexOf("/* ================= препараты");
assert.ok(from > 0 && to > from, "не найден блок расчётов в index.html");
const E = new Function("document", "localStorage", html.slice(from, to) + "\nreturn {deidentify, docKind, egfr, news2, sofaAt, akiStage, sortAsc, H};")({querySelector:() => null}, null);

const masked = s => E.deidentify(s).text;

test("обезличивание: ФИО во всех типовых записях (сценарий 11 PRD)", () => {
  assert.equal(masked("ФИО: Сапарбеков Ерлан Мухтарович"), "ФИО: [ФИО]");
  assert.equal(masked("осмотрена с врачом Мусина Б. Ж."), "осмотрена с врачом [ФИО]");
  assert.equal(masked("Б. Ж. Мусина"), "[ФИО]");
  assert.equal(masked("Әлия Қыдырбекқызы Нұрланова, 45 лет"), "[ФИО], 45 лет");
  assert.equal(masked("Пациент: Сапарбеков Е. М., 52 года"), "Пациент: [ФИО], 52 года");
  assert.equal(masked("ФИО | Иванов Иван Иванович | Дата рождения 12.03.1960"), "ФИО | [ФИО] | Дата рождения 12.03.1960");
});

test("обезличивание: ИИН, телефон, e-mail, адрес, документы", () => {
  assert.equal(masked("ИИН 870101300123"), "ИИН [ИИН]");
  assert.equal(masked("870101300123"), "[ИИН]");
  assert.equal(masked("Тел.: +7 (701) 123-45-67"), "Тел.: [телефон]");
  assert.equal(masked("моб. 87011234567"), "моб. [телефон]");
  assert.equal(masked("e-mail: aliya.n@mail.kz"), "e-mail: [e-mail]");
  assert.equal(masked("Адрес: г. Алматы, мкр. Самал-2, д. 33, кв. 15"), "Адрес: [адрес]");
  assert.equal(masked("проживает: ул. Абая 10, кв. 5"), "проживает: [адрес]");
  assert.equal(masked("Паспорт № N12345678"), "Паспорт № [документ]");
  assert.equal(E.deidentify("ИИН 870101300123, тел. 87011234567").n, 2);
});

test("обезличивание не трогает клинические данные", () => {
  for (const s of ["Апластическая анемия", "ОМЛ М4 по FAB", "История болезни № 4417", "Меропенем 1 г в/в каждые 8 ч",
    "Гемоглобин 96 г/л, тромбоциты 35×10⁹/л, креатинин 154 мкмоль/л", "АД 110/70, ЧСС 96, SpO₂ 94%, t 38,2",
    "Дата поступления 22.11.2026 08:30, масса 70 кг, рост 175 см", "Консультация кардиолога", "Больной в сознании, контактен"])
    assert.deepEqual(E.deidentify(s), {text:s, n:0}, s);
});

test("метка источника импорта", () => {
  assert.equal(E.docKind("лист.docx"), "Word");
  assert.equal(E.docKind("выписка.pdf"), "PDF");
  assert.equal(E.docKind("выписка.pdf, лист.docx"), "документ");
  assert.equal(E.docKind("дневник.md"), "Markdown");
  assert.equal(E.docKind("выписка.html"), "HTML");
  assert.equal(E.docKind("выписка.HTM"), "HTML");
  assert.equal(E.docKind("заметки.txt"), "текст");
  assert.equal(E.docKind("дневник.md, лист.docx, выписка.html"), "документ");
  assert.equal(E.docKind("старая запись"), "PDF"); // записи, внесённые до появления других форматов
});

test("СКФ CKD-EPI 2021", () => {
  assert.equal(Math.round(E.egfr(250, 68, "m")), 24);   // 2,83 мг/дл: 142 × (2,83/0,9)^−1,2 × 0,9938^68
  assert.equal(Math.round(E.egfr(80, 68, "m")), 92);
  assert.equal(E.egfr(null, 68, "m"), null);
  assert.equal(E.egfr(80, "", "m"), null);
});
