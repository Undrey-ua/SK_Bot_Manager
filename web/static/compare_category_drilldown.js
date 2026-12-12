(function () {
  const modal = document.getElementById("compare-category-modal");
  const body = document.getElementById("compare-category-body");
  const titleEl = document.getElementById("compare-category-title");
  if (!modal || !body) return;

  function closeModal() {
    modal.hidden = true;
    document.body.classList.remove("modal-open");
  }

  function buildQuery(btn) {
    const params = new URLSearchParams(window.location.search);
    params.set("category", btn.getAttribute("data-category") || "");
    params.set("side", btn.getAttribute("data-side") || "");
    return params;
  }

  async function openFromButton(btn) {
    const params = buildQuery(btn);
    const title = btn.getAttribute("data-title");
    if (titleEl && title) titleEl.textContent = title;
    body.innerHTML = '<p class="muted">Завантаження…</p>';
    modal.hidden = false;
    document.body.classList.add("modal-open");
    try {
      const res = await fetch(
        `/analytics/partials/compare-category-clients?${params.toString()}`,
        { credentials: "same-origin" }
      );
      if (!res.ok) throw new Error("Помилка завантаження");
      body.innerHTML = await res.text();
    } catch (_) {
      body.innerHTML =
        '<p class="modal__error">Не вдалося завантажити список торгових точок.</p>';
    }
  }

  document.querySelectorAll(".compare-category-hit").forEach((btn) => {
    btn.addEventListener("click", () => openFromButton(btn));
  });

  modal.querySelectorAll("[data-close-compare-category]").forEach((el) => {
    el.addEventListener("click", closeModal);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !modal.hidden) closeModal();
  });
})();
