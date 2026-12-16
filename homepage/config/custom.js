// A Homepage tile has one link. On the repo tiles, make the CI line open its own
// GitHub page. Matches on the label text (from services.yaml), not on Homepage's CSS classes. If an
// upgrade breaks it, the numbers still show and the tile's own link still works.
(() => {
  const PAGES = { CI: "actions" };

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

// Tag each repo tile with how long ago it was pushed, and each group with its name, so custom.css
// can colour them. Reads the "Pushed" text on screen ("3 hours ago", "yesterday", "last week"):
// the browser never sees the raw timestamp. Unreadable text just leaves the tile plain.
(() => {
  const DAYS = { second: 0, minute: 0, hour: 0, day: 1, week: 7, month: 31, year: 365 };

  function ageInDays(text) {
    if (/^(now|today)$/i.test(text) || /^this (second|minute|hour)$/i.test(text)) return 0;
    if (/^yesterday$/i.test(text)) return 1;
    const m = text.match(/^(\d+|last)\s+(second|minute|hour|day|week|month|year)s?(\s+ago)?$/i);
    if (!m) return null;
    return (m[1].toLowerCase() === "last" ? 1 : Number(m[1])) * DAYS[m[2].toLowerCase()];
  }

  const bucket = (days) => (days < 1 ? "day" : days < 7 ? "week" : days < 31 ? "month" : "old");

  function tag() {
    for (const group of document.querySelectorAll(".services-group")) {
      const name = group.querySelector(".service-group-name")?.textContent.trim();
      if (name && group.dataset.group !== name) group.dataset.group = name;
    }
    for (const block of document.querySelectorAll(".service-block")) {
      const parts = [...block.children].map((n) => n.textContent.trim());
      if (!parts.includes("Pushed")) continue;
      const days = ageInDays(parts.find((t) => t !== "Pushed") ?? "");
      const tile = block.closest(".service");
      if (days === null || !tile) continue;
      block.dataset.pushed = "";
      tile.dataset.age = bucket(days);
    }
    // CI status: the element right after the "CI" label holds the status, then the run's age.
    for (const label of document.querySelectorAll(".service-container div")) {
      if (label.children.length || label.textContent.trim() !== "CI") continue;
      const status = label.nextElementSibling?.firstElementChild;
      const value = status?.textContent.trim();
      if (value && status.dataset.ci !== value) status.dataset.ci = value;
    }
  }

  // Tiles fill in after load, refresh every 5 minutes and re-render on tab switches.
  // Setting data- attributes doesn't count as a change here, so this can't loop.
  new MutationObserver(tag).observe(document.documentElement, {
    childList: true,
    characterData: true,
    subtree: true,
  });
  tag();
})();
