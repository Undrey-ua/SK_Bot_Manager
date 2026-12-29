(function () {
  const searchInput = document.getElementById("catalog-search");
  const noResults = document.getElementById("catalog-no-results");
  const expandBtn = document.getElementById("catalog-expand");
  const collapseBtn = document.getElementById("catalog-collapse");
  const stands = Array.from(document.querySelectorAll("[data-catalog-stand]"));

  function collectionsOf(stand) {
    return Array.from(stand.querySelectorAll("[data-catalog-collection]"));
  }

  function setOpen(open) {
    document.querySelectorAll("[data-catalog-collection]").forEach((el) => {
      el.open = open;
    });
  }

  function applySearch() {
    const query = (searchInput && searchInput.value ? searchInput.value : "")
      .trim()
      .toLowerCase();
    let visibleStands = 0;

    stands.forEach((stand) => {
      const standText = stand.getAttribute("data-search") || "";
      const standHit = !query || standText.includes(query);
      let visibleCollections = 0;

      collectionsOf(stand).forEach((collection) => {
        const collectionText = collection.getAttribute("data-search") || "";
        const collectionName = ((collection.querySelector("strong") || {}).textContent || "").toLowerCase();
        const collectionHit = !query || standHit || collectionText.includes(query);
        collection.hidden = !collectionHit;
        if (!collectionHit) return;
        visibleCollections += 1;

        const articles = Array.from(collection.querySelectorAll("[data-catalog-article]"));
        const articleMatch = articles.some((article) =>
          (article.getAttribute("data-search") || "").includes(query)
        );
        const articleQuery = Boolean(
          query && !standHit && articleMatch && collectionName !== query
        );
        articles.forEach((article) => {
          const articleText = article.getAttribute("data-search") || "";
          article.hidden = Boolean(articleQuery && !articleText.includes(query));
        });
        collection.querySelectorAll("[data-article-chip]").forEach((chip) => {
          const chipText = chip.getAttribute("data-article-chip") || "";
          chip.classList.toggle("is-match", Boolean(query && chipText.includes(query)));
        });
        if (query && collectionHit) collection.open = true;
      });

      const showStand = !query || standHit || visibleCollections > 0;
      stand.hidden = !showStand;
      if (showStand) visibleStands += 1;
    });

    if (noResults) noResults.hidden = visibleStands > 0;
  }

  function openFromHash() {
    const hash = (location.hash || "").replace("#", "");
    if (!hash) return;
    const target = document.getElementById(hash);
    if (!target) return;
    if (target.matches("[data-catalog-collection]")) target.open = true;
    const parent = target.closest("[data-catalog-collection]");
    if (parent) parent.open = true;
    target.scrollIntoView({ block: "start" });
  }

  if (searchInput) {
    searchInput.addEventListener("input", applySearch);
  }
  if (expandBtn) expandBtn.addEventListener("click", () => setOpen(true));
  if (collapseBtn) collapseBtn.addEventListener("click", () => setOpen(false));
  openFromHash();
  window.addEventListener("hashchange", openFromHash);
})();
