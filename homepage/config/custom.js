// A Homepage tile has one link. On the repo tiles, make the PRs, Issues and CI numbers open their own
// GitHub page. Matches on the label text (from services.yaml), not on Homepage's CSS classes. If an
// upgrade breaks it, the numbers still show and the tile's own link still works.
(() => {
  const PAGES = { PRs: "pulls", Issues: "issues", CI: "actions" };

  function find(target) {
    const tile = target.closest?.(".service");
    const repo = tile?.querySelector('a[href^="https://github.com/"]')?.href;
    if (!repo || target.closest("a, button")) return null;
    for (let el = target; el && el !== tile; el = el.parentElement) {
      const label = [el, ...el.children]
        .filter((n) => !n.children.length) // the label itself, not a wrapper around it
        .map((n) => n.textContent.trim())
        .find((t) => Object.hasOwn(PAGES, t));
      if (label) return { el, url: `${repo}/${PAGES[label]}` };
    }
    return null;
  }

  document.addEventListener("mouseover", (e) => {
    const hit = find(e.target);
    if (hit) hit.el.style.cursor = "pointer";
  });
  document.addEventListener("click", (e) => {
    const hit = find(e.target);
    if (hit) window.open(hit.url, "_blank", "noopener");
  });
})();
