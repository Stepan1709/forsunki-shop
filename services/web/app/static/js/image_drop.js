/* Загрузка картинок товара перетаскиванием, выбором файла или вставкой из буфера (Ctrl+V).
 *
 * Прогрессивное улучшение: без JavaScript форма остаётся обычной (выбрать файлы, нажать «Загрузить»).
 * Файлы отправляются по одному на тот же адрес, что и обычная форма, с заголовком Accept: application/json
 * (сервер тогда отвечает JSON, без перенаправления). Один файл на запрос: ошибка одного файла не мешает остальным,
 * у каждого свой прогресс, и запрос не упирается в лимит размера тела у nginx.
 * Проверка в браузере (тип, размер, число свободных мест) только экономит запрос: настоящая проверка на сервере.
 */
(() => {
  "use strict";

  const REPORT_KEY = "imageDropReport";
  const ALLOWED = ["image/jpeg", "image/png", "image/webp"];
  const MEGABYTE = 1024 * 1024;

  const hasFiles = (event) => Array.from(event.dataTransfer?.types || []).includes("Files");

  function row(list, name) {
    const li = document.createElement("li");
    li.className = "space-y-1 rounded border border-slate-700 px-3 py-2 text-sm";
    const head = document.createElement("div");
    head.className = "flex items-center justify-between gap-2";
    const title = document.createElement("span");
    title.className = "truncate";
    title.textContent = name;
    const status = document.createElement("span");
    status.className = "shrink-0 text-xs text-slate-300";
    head.append(title, status);
    const bar = document.createElement("div");
    bar.className = "h-1 bg-slate-700";
    const fill = document.createElement("div");
    fill.className = "h-1 w-0 bg-brand-500";
    bar.append(fill);
    li.append(head, bar);
    list.append(li);
    const api = {
      progress(value) {
        fill.style.width = `${Math.round(value * 100)}%`;
      },
      done(text) {
        fill.style.width = "100%";
        status.textContent = text;
        status.className = "shrink-0 text-xs text-tone-4";
      },
      fail(text) {
        bar.remove();
        status.textContent = text;
        status.className = "shrink-0 text-xs text-brand-300";
      },
      status(text) {
        status.textContent = text;
      },
    };
    return api;
  }

  function upload(url, csrf, file, onProgress) {
    return new Promise((resolve) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.setRequestHeader("Accept", "application/json");
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.responseType = "json";
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
      xhr.onload = () => resolve({ status: xhr.status, body: xhr.response });
      xhr.onerror = () => resolve({ status: 0, body: null });
      const data = new FormData();
      data.append("files", file, file.name);
      xhr.send(data);
    });
  }

  /* Снимок с телефона (3-8 МБ) уменьшается до maxSide по длинной стороне и сохраняется как JPEG. Перерисовка заодно
   * убирает метаданные файла, в том числе координаты съёмки. Не получилось: возвращаем исходный файл. */
  async function shrink(file, maxSide) {
    try {
      const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
      const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      const context = canvas.getContext("2d");
      context.fillStyle = "#fff"; // у JPEG нет прозрачности: без подложки она стала бы чёрной
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close();
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
      return blob ? new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" }) : file;
    } catch (_) {
      return file;
    }
  }

  function showReport(list) {
    let saved = null;
    try {
      saved = JSON.parse(sessionStorage.getItem(REPORT_KEY) || "null");
      sessionStorage.removeItem(REPORT_KEY);
    } catch (_) {
      return;
    }
    if (!saved) return;
    const summary = row(list, `Загружено изображений: ${saved.uploaded}`);
    summary.done("готово");
    for (const problem of saved.problems) row(list, problem).fail("не загружено");
  }

  function init(form) {
    const input = form.querySelector('input[type="file"]');
    const zone = form.querySelector("[data-dropzone]");
    const list = form.querySelector("[data-upload-list]");
    const fallback = form.querySelector("[data-fallback]");
    const csrf = form.querySelector('input[name="csrf_token"]')?.value || "";
    const url = form.dataset.url;
    const maxBytes = Number(form.dataset.maxBytes);
    const maxSide = Number(form.dataset.maxSide || 0); // 0: отправлять файлы как есть
    let slots = Number(form.dataset.slots);
    let busy = false;
    const queue = [];
    const report = { uploaded: 0, problems: [] };
    if (!input || !zone || !list || !url) return;

    // Включаем улучшенный вид: нативное поле остаётся в форме (для клавиатуры и экранных читалок), но не мозолит глаза.
    input.classList.add("sr-only");
    input.removeAttribute("required");
    fallback?.classList.add("hidden");
    showReport(list);

    const reject = (name, text) => {
      row(list, name).fail(text);
      report.problems.push(`${name}: ${text}`);
    };

    function accept(file, index) {
      const name = file.name && file.name !== "image.png" ? file.name : `вставка-${Date.now()}-${index}.png`;
      if (!ALLOWED.includes(file.type)) return reject(name, "нужен JPEG, PNG или WebP");
      if (file.size === 0) return reject(name, "пустой файл");
      if (!maxSide && file.size > maxBytes) return reject(name, `больше ${Math.round(maxBytes / MEGABYTE)} МБ`);
      if (slots <= 0) return reject(name, "достигнут лимит изображений");
      slots -= 1;
      queue.push({ file, name, view: row(list, name) });
    }

    async function run() {
      if (busy) return;
      busy = true;
      while (queue.length) {
        const { file: original, name, view } = queue.shift();
        view.status("загрузка…");
        const file = maxSide ? await shrink(original, maxSide) : original;
        if (file.size > maxBytes) {
          const text = `больше ${Math.round(maxBytes / MEGABYTE)} МБ`;
          view.fail(text);
          report.problems.push(`${name}: ${text}`);
          slots += 1;
          continue;
        }
        const answer = await upload(url, csrf, file, (value) => view.progress(value));
        const body = answer.body;
        if (answer.status === 200 && body && body.uploaded > 0) {
          report.uploaded += body.uploaded;
          view.done("загружено");
        } else {
          const text =
            body && body.problems && body.problems.length
              ? body.problems.join("; ").replace(`${file.name}: `, "")
              : answer.status === 0
                ? "нет связи с сервером"
                : answer.status === 403
                  ? "сессия устарела, обновите страницу"
                  : `ошибка ${answer.status}`;
          view.fail(text);
          report.problems.push(`${name}: ${text}`);
          if (/лимит/.test(text)) slots = 0;
        }
      }
      busy = false;
      if (report.uploaded > 0) {
        // Миниатюры рисует сервер: обновляем страницу, а итог (в том числе ошибки) показываем после неё.
        try {
          sessionStorage.setItem(REPORT_KEY, JSON.stringify(report));
        } catch (_) {
          /* без хранилища обойдёмся: страница всё равно обновится */
        }
        window.location.reload();
      }
    }

    function handle(files) {
      Array.from(files).forEach(accept);
      run();
      input.value = "";
    }

    zone.addEventListener("dragenter", (e) => hasFiles(e) && (e.preventDefault(), zone.classList.add("is-over")));
    zone.addEventListener("dragover", (e) => hasFiles(e) && (e.preventDefault(), zone.classList.add("is-over")));
    zone.addEventListener("dragleave", (e) => !zone.contains(e.relatedTarget) && zone.classList.remove("is-over"));
    zone.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      zone.classList.remove("is-over");
      handle(e.dataTransfer.files);
    });
    input.addEventListener("change", () => handle(input.files));

    // Промах мимо зоны не должен открывать картинку в этой же вкладке (так браузер обходится с брошенным файлом).
    window.addEventListener("dragover", (e) => hasFiles(e) && e.preventDefault());
    window.addEventListener("drop", (e) => hasFiles(e) && !zone.contains(e.target) && e.preventDefault());

    // Ctrl+V: скриншот или скопированная картинка, если курсор не в поле ввода.
    document.addEventListener("paste", (e) => {
      if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
      const files = Array.from(e.clipboardData?.files || []).filter((f) => f.type.startsWith("image/"));
      if (!files.length) return;
      e.preventDefault();
      handle(files);
    });
  }

  document.querySelectorAll("form[data-image-drop]").forEach(init);
})();
