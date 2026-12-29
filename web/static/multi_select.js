(function () {
  function selectedBoxes(root) {
    return Array.from(root.querySelectorAll('input[type="checkbox"][name]')).filter(
      (box) => box.checked
    );
  }

  function labelFor(root) {
    const allLabel = root.getAttribute("data-all-label") || "Усі";
    const selected = selectedBoxes(root);
    if (!selected.length) return allLabel;
    const names = selected.map((box) => {
      const text = box.parentElement && box.parentElement.querySelector("span");
      return text ? text.textContent.trim() : box.value;
    });
    if (names.length <= 2) return names.join(", ");
    return names.length + " обрано";
  }

  function sync(root) {
    const allBox = root.querySelector("[data-multi-all]");
    const selected = selectedBoxes(root);
    if (allBox) allBox.checked = selected.length === 0;
    const value = root.querySelector(".multi-select__value");
    if (value) value.textContent = labelFor(root);
  }

  function close(root) {
    const menu = root.querySelector(".multi-select__menu");
    const toggle = root.querySelector(".multi-select__toggle");
    if (menu) menu.hidden = true;
    if (toggle) toggle.setAttribute("aria-expanded", "false");
    root.classList.remove("is-open");
  }

  function open(root) {
    document.querySelectorAll("[data-multi-select].is-open").forEach((other) => {
      if (other !== root) close(other);
    });
    const menu = root.querySelector(".multi-select__menu");
    const toggle = root.querySelector(".multi-select__toggle");
    if (menu) menu.hidden = false;
    if (toggle) toggle.setAttribute("aria-expanded", "true");
    root.classList.add("is-open");
  }

  function bind(root) {
    const toggle = root.querySelector(".multi-select__toggle");
    const allBox = root.querySelector("[data-multi-all]");
    if (!toggle) return;

    toggle.addEventListener("click", (event) => {
      event.preventDefault();
      if (root.classList.contains("is-open")) close(root);
      else open(root);
    });

    if (allBox) {
      allBox.addEventListener("change", () => {
        if (allBox.checked) {
          root.querySelectorAll('input[type="checkbox"][name]').forEach((box) => {
            box.checked = false;
          });
        }
        sync(root);
      });
    }

    root.querySelectorAll('input[type="checkbox"][name]').forEach((box) => {
      box.addEventListener("change", () => {
        if (allBox && box.checked) allBox.checked = false;
        sync(root);
      });
    });

    sync(root);
  }

  document.querySelectorAll("[data-multi-select]").forEach(bind);

  document.addEventListener("click", (event) => {
    document.querySelectorAll("[data-multi-select].is-open").forEach((root) => {
      if (!root.contains(event.target)) close(root);
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    document.querySelectorAll("[data-multi-select].is-open").forEach(close);
  });
})();
