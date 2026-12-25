/* Кнопки «Заказать ремонт» ведут на /repair#repair-box. Страница открывается сверху и плавно прокручивается к заявке:
 * видно, что выше есть цены и описание. Подключается без defer, до формы: иначе браузер успел бы прыгнуть к якорю сам.
 * Без JavaScript или при выключенной анимации в системе остаётся обычный мгновенный переход к якорю.
 */
(() => {
  "use strict";
  if (window.location.hash !== "#repair-box") return;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  // Убираем якорь из адреса: браузер не прыгает сам, а обновление страницы не прокручивает её повторно.
  window.history.replaceState(window.history.state, "", window.location.pathname);

  let touched = false; // человек начал листать сам: не мешаем
  const stop = () => (touched = true);
  ["wheel", "touchstart", "keydown"].forEach((name) => window.addEventListener(name, stop, { once: true, passive: true }));

  window.addEventListener("load", () => {
    // Короткая пауза, чтобы глаз успел увидеть начало страницы.
    setTimeout(() => {
      if (!touched) document.getElementById("repair-box")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 350);
  });
})();
