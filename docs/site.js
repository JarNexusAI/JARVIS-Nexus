(() => {
  "use strict";
  const validRepo = (value) => /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\/[A-Za-z0-9_.-]{1,100}$/.test(value);
  const configured = document.documentElement.dataset.repository || "";
  let repository = validRepo(configured.trim()) ? configured.trim() : "";
  // Project Pages: owner.github.io/repository/. A custom domain or root
  // page uses the explicit data-repository setting; never invent a URL.
  if (!repository && location.protocol === "https:") {
    const host = location.hostname.match(/^([a-z0-9-]+)\.github\.io$/i);
    const first = location.pathname.split("/").filter(Boolean)[0] || "";
    const inferred = host && first ? host[1] + "/" + first : "";
    if (validRepo(inferred) && first !== "." && first !== "..") repository = inferred;
  }
  if (!repository) return;
  const url = "https://github.com/" + repository.split("/").map(encodeURIComponent).join("/") + "/releases";
  document.querySelectorAll("[data-release-link]").forEach((link) => { link.href = url; });
  const note = document.getElementById("release-note");
  if (note) note.textContent = "Публичная сборка пока не размещена. Следите за GitHub Releases.";
})();
