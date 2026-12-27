/* Яндекс Метрика. Файл подключается сервером, только если посетитель согласился на аналитику (см. app/metrika.py).
 *
 * Просмотр отправляем сами (defer: true), а не при инициализации: так из адреса можно убрать лишнее. В параметрах
 * встречаются поля заявки и адрес возврата после входа, в адресе заказа его номер.
 */
(() => {
  "use strict";
  const id = Number(document.currentScript.dataset.id);
  // Фильтры магазина и метки рекламы. Остальные параметры в Метрику не уходят.
  const ALLOWED = /^(q|class|manufacturer|type|actuator|condition|vehicle|fit|utm_\w+|yclid|ysclid|gclid)$/;
  const UUID = /[0-9a-f]{8}-[0-9a-f-]{27}/gi;

  window.ym = window.ym || function () { (window.ym.a = window.ym.a || []).push(arguments); };
  window.ym.l = Date.now();
  const loader = document.createElement("script");
  loader.async = true;
  loader.src = "https://mc.yandex.ru/metrika/tag.js";
  document.head.append(loader);

  const cleanUrl = (raw) => {
    const url = new URL(raw, window.location.origin);
    for (const name of [...url.searchParams.keys()]) if (!ALLOWED.test(name)) url.searchParams.delete(name);
    url.pathname = url.pathname.replace(UUID, "id");
    url.hash = "";
    return url.href;
  };

  let current = "";
  const hit = (referer) => {
    const url = cleanUrl(window.location.href);
    if (url === current) return;
    current = url;
    window.ym(id, "hit", url, { title: document.title.replace(/[0-9A-F]{8}(?=:)/, ""), referer });
  };
  const goal = (name) => window.ym(id, "reachGoal", name);

  // Достигнутые цели сервер помечает в разметке: <span data-goal="...">. Каждая отметка срабатывает один раз.
  const collect = (root) => {
    const marks = [...root.querySelectorAll("[data-goal]")];
    if (root.matches?.("[data-goal]")) marks.push(root);
    for (const mark of marks) {
      goal(mark.dataset.goal);
      mark.removeAttribute("data-goal");
    }
  };

  // Карты и Вебвизор включены явно: без этого кабинет Метрики считает их выключенными в коде.
  const options = {
    defer: true, clickmap: true, trackLinks: true, accurateTrackBounce: true, webvisor: true,
  };

  // Внутри страницы Метрики (карта кликов) счётчик только рисует карту: просмотр владельца не должен попасть в отчёты.
  if (window.self !== window.top) {
    window.ym(id, "init", options);
    return;
  }

  window.ym(id, "init", options);

  document.addEventListener("DOMContentLoaded", () => {
    hit(document.referrer ? cleanUrlOrOrigin(document.referrer) : "");
    collect(document.body);
    // Магазин меняет адрес и результаты без перезагрузки страницы (htmx).
    for (const name of ["htmx:pushedIntoHistory", "htmx:historyRestore"]) {
      document.body.addEventListener(name, () => { const from = current; hit(from); });
    }
    document.body.addEventListener("htmx:load", (event) => collect(event.detail.elt));

    const started = new Set();
    document.body.addEventListener("input", (event) => {
      const name = event.target.closest?.("form[data-goal-start]")?.dataset.goalStart;
      if (!name || started.has(name)) return;
      started.add(name);
      goal(name);
    });
    document.body.addEventListener("click", (event) => {
      const name = event.target.closest?.("a[data-goal-click]")?.dataset.goalClick;
      if (name) goal(name);
    });
  });

  // Свой адрес чистим так же, чужой (поиск, реклама) передаём как есть.
  function cleanUrlOrOrigin(raw) {
    return new URL(raw).origin === window.location.origin ? cleanUrl(raw) : raw;
  }
})();
