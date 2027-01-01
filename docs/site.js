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

(() => {
  "use strict";
  const frame = document.querySelector("[data-mascot-carousel]");
  if (!frame) return;
  const viewport = frame.querySelector("[data-mascot-viewport]");
  const controls = frame.querySelector("[data-mascot-controls]");
  const pause = frame.querySelector("[data-mascot-pause]");
  const status = frame.querySelector("[data-mascot-status]");
  const slides = Array.from(viewport.querySelectorAll("[data-mascot]"));
  const dots = Array.from(controls.querySelectorAll("[data-mascot-index]"));
  if (slides.length !== 6 || slides.length !== dots.length || !pause || !status) return;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let active = 0, timer = 0, settle = 0, manualPause = false;
  let hovered = false, focused = false, visible = true, gesture = null;
  const stop = () => { clearTimeout(timer); timer = 0; };
  const autoplay = () => !manualPause && !reduce.matches && !hovered && !focused && visible && !document.hidden;
  const schedule = () => {
    stop();
    if (autoplay()) timer = setTimeout(() => move(active + 1, 1, false), 6200);
  };
  const clearMotion = () => {
    clearTimeout(settle);
    slides.forEach((slide, i) => {
      delete slide.dataset.motion;
      slide.hidden = i !== active;
      slide.classList.toggle("is-active", i === active);
      slide.setAttribute("aria-hidden", String(i !== active));
    });
  };
  const move = (next, direction, announce) => {
    next = (next + slides.length) % slides.length;
    clearMotion();
    if (next !== active) {
      const old = slides[active], incoming = slides[next];
      active = next;
      old.setAttribute("aria-hidden", "true");
      old.classList.remove("is-active");
      incoming.hidden = false;
      incoming.classList.add("is-active");
      incoming.setAttribute("aria-hidden", "false");
      if (reduce.matches) old.hidden = true;
      else {
        const suffix = direction < 0 ? "prev" : "next";
        old.dataset.motion = "out-" + suffix;
        incoming.dataset.motion = "in-" + suffix;
        settle = setTimeout(clearMotion, 460);
      }
      dots.forEach((dot, i) => {
        if (i === active) dot.setAttribute("aria-current", "true");
        else dot.removeAttribute("aria-current");
      });
      if (announce) status.textContent = dots[active].getAttribute("aria-label");
    }
    schedule();
  };
  dots.forEach((dot, i) => dot.addEventListener("click", () => move(i, i < active ? -1 : 1, true)));
  viewport.addEventListener("keydown", e => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault(); const n = e.key === "ArrowLeft" ? -1 : 1;
      move(active + n, n, true);
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault(); move(e.key === "Home" ? 0 : slides.length - 1, e.key === "Home" ? -1 : 1, true);
    }
  });
  viewport.addEventListener("pointerdown", e => {
    if (!e.isPrimary || (e.pointerType === "mouse" && e.button !== 0)) return;
    gesture = {id:e.pointerId,x:e.clientX,y:e.clientY};
    stop();
    try { viewport.setPointerCapture(e.pointerId); } catch (_) {}
  });
  viewport.addEventListener("pointerup", e => {
    if (!gesture || gesture.id !== e.pointerId) return;
    const dx = e.clientX - gesture.x, dy = e.clientY - gesture.y;
    gesture = null;
    if (Math.abs(dx) > 28 && Math.abs(dx) > 1.3 * Math.abs(dy)) {
      const n = dx < 0 ? 1 : -1; move(active + n, n, true);
    } else schedule();
  });
  viewport.addEventListener("pointercancel", () => { gesture = null; schedule(); });
  pause.addEventListener("click", () => {
    manualPause = !manualPause;
    const label = manualPause ? "Продолжить автосмену" : "Приостановить автосмену";
    pause.setAttribute("aria-label", label); pause.title = label;
    pause.firstElementChild.textContent = manualPause ? "▶" : "Ⅱ";
    frame.classList.toggle("is-paused", manualPause);
    if (manualPause) stop(); else schedule();
  });
  frame.addEventListener("pointerenter", e => { if (e.pointerType === "mouse") { hovered = true; stop(); }});
  frame.addEventListener("pointerleave", () => { hovered = false; schedule(); });
  frame.addEventListener("focusin", () => { focused = true; stop(); });
  frame.addEventListener("focusout", e => { if (!frame.contains(e.relatedTarget)) { focused = false; schedule(); }});
  document.addEventListener("visibilitychange", schedule);
  reduce.addEventListener("change", () => { clearMotion(); schedule(); });
  if ("IntersectionObserver" in window) new IntersectionObserver(entries => {
    visible = entries.some(entry => entry.isIntersecting); schedule();
  }, {threshold:.2}).observe(frame);
  controls.hidden = false;
  clearMotion(); schedule();
})();
