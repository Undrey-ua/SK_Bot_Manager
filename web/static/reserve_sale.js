(function () {
  const modal = document.getElementById("reserve-sale-modal");
  if (!modal) return;

  const form = document.getElementById("reserve-sale-form");
  const reserveIdInput = document.getElementById("reserve-sale-id");
  const metaEl = document.getElementById("reserve-sale-meta");
  const brandSel = document.getElementById("reserve-sale-brand");
  const articleSel = document.getElementById("reserve-sale-article");
  const qtyInput = document.getElementById("reserve-sale-quantity");
  const errEl = document.getElementById("reserve-sale-error");

  function showError(msg) {
    if (!errEl) return;
    if (msg) {
      errEl.textContent = msg;
      errEl.hidden = false;
    } else {
      errEl.textContent = "";
      errEl.hidden = true;
    }
  }

  function fillSelect(select, items, placeholder) {
    if (!select) return;
    select.innerHTML = `<option value="">${placeholder}</option>`;
    items.forEach((item) => {
      const opt = document.createElement("option");
      opt.value = String(item.id);
      opt.textContent = item.name;
      select.appendChild(opt);
    });
  }

  async function loadArticles(brandId, selectedArticleId) {
    if (!articleSel) return;
    fillSelect(articleSel, [], "Завантаження…");
    articleSel.disabled = true;
    if (!brandId) {
      fillSelect(articleSel, [], "Спочатку оберіть колекцію");
      return;
    }
    const res = await fetch(`/api/form/articles?brand_id=${encodeURIComponent(brandId)}`, {
      credentials: "same-origin",
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || "Помилка завантаження артикулів");
    }
    const articles = await res.json();
    if (!articles.length) {
      fillSelect(articleSel, [], "Немає артикулів у колекції");
      articleSel.required = false;
      articleSel.disabled = true;
      return;
    }
    fillSelect(articleSel, articles, "Оберіть артикул");
    articleSel.required = true;
    articleSel.disabled = false;
    if (selectedArticleId) {
      articleSel.value = String(selectedArticleId);
    }
  }

  function closeModal() {
    modal.hidden = true;
    document.body.classList.remove("modal-open");
    if (form) form.reset();
    if (brandSel) {
      brandSel.innerHTML = '<option value="">—</option>';
      brandSel.disabled = true;
    }
    if (articleSel) {
      articleSel.innerHTML = '<option value="">—</option>';
      articleSel.disabled = true;
    }
    showError("");
  }

  async function openModal(reserveId) {
    modal.hidden = false;
    document.body.classList.add("modal-open");
    showError("");
    if (reserveIdInput) reserveIdInput.value = String(reserveId);
    if (brandSel) {
      brandSel.disabled = true;
      brandSel.innerHTML = '<option value="">Завантаження…</option>';
    }
    if (articleSel) {
      articleSel.disabled = true;
      articleSel.innerHTML = '<option value="">Спочатку оберіть колекцію</option>';
    }
    if (qtyInput) qtyInput.value = "";

    try {
      const res = await fetch(`/api/reserves/${reserveId}/brands`, {
        credentials: "same-origin",
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || "Помилка завантаження");
      }
      const data = await res.json();
      if (metaEl) {
        metaEl.textContent = `${data.client_name} · резерв #${data.reserve_id} · ${data.material} — ${data.reserve_qty} кв. м`;
      }
      fillSelect(brandSel, data.brands || [], "Оберіть колекцію");
      brandSel.disabled = !(data.brands && data.brands.length);
      if (data.selected_brand_id) {
        brandSel.value = String(data.selected_brand_id);
        await loadArticles(data.selected_brand_id, data.selected_article_id);
      }
      if (qtyInput && data.reserve_qty) qtyInput.value = data.reserve_qty;
      if (!data.brands || data.brands.length === 0) {
        showError("У клієнта немає стендів і свотчів із відомими колекціями");
      }
    } catch (e) {
      showError(e.message || "Не вдалося завантажити дані резерву");
      if (brandSel) {
        brandSel.innerHTML = '<option value="">Помилка</option>';
      }
    }
  }

  if (brandSel) {
    brandSel.addEventListener("change", () => {
      showError("");
      loadArticles(brandSel.value).catch((e) => {
        showError(e.message || "Не вдалося завантажити артикули");
      });
    });
  }

  document.querySelectorAll("[data-open-reserve-sale]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-reserve-id");
      if (id) openModal(id);
    });
  });

  modal.querySelectorAll("[data-close-modal]").forEach((el) => {
    el.addEventListener("click", closeModal);
  });
})();
