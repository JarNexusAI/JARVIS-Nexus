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
  // Never rewrite pinned installer links or the release notice.
})();

(() => {
  "use strict";
  const picker = document.querySelector("[data-release-picker]");
  const select = document.querySelector("#release-version");
  const history = document.querySelector("#release-history");
  if (!picker || !select || !history) return;
  const entries = Array.from(history.children).filter(entry => entry.hasAttribute("data-release-version"));
  const versions = entries.map(entry => entry.dataset.releaseVersion);
  const latest = "0.1.14.8";
  const status = picker.querySelector("[role=status]");
  if (versions.length !== 3 || new Set(versions).size !== 3 || versions[0] !== latest ||
      Array.from(select.options, option => option.value).join("|") !== versions.join("|")) return;
  const show = (requested) => {
    const version = versions.includes(requested) ? requested : latest;
    select.value = version;
    entries.forEach(entry => { entry.hidden = entry.dataset.releaseVersion !== version; });
    if (status) status.textContent = "Показано обновление " + version;
  };
  show(latest);
  picker.hidden = false;
  select.addEventListener("change", () => show(select.value));
  // The history tab always opens on the latest release, including after a back/forward restore.
  window.addEventListener("pageshow", () => show(latest));
})();
