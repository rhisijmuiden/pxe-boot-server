// PXE Boot Server docs: theme, copy buttons, table of contents highlight, lightbox, tabs.
(() => {
  const r = document.documentElement;
  try { const t = localStorage.getItem("theme"); if (t) r.dataset.theme = t; } catch (e) { /* private mode */ }
  document.getElementById("themeBtn")?.addEventListener("click", () => {
    r.dataset.theme = r.dataset.theme === "light" ? "dark" : "light";
    try { localStorage.setItem("theme", r.dataset.theme); } catch (e) { /* ignore */ }
  });

  const label = r.lang === "nl" ? ["Kopieer", "Gekopieerd"] : ["Copy", "Copied"];
  const copy = (btn, text) => navigator.clipboard.writeText(text).then(() => {
    btn.textContent = label[1]; btn.classList.add("done");
    setTimeout(() => { btn.textContent = label[0]; btn.classList.remove("done"); }, 1600);
  });
  document.querySelectorAll("pre").forEach((pre) => {
    const b = document.createElement("button");
    b.className = "copy"; b.type = "button"; b.textContent = label[0];
    b.addEventListener("click", () => copy(b, pre.querySelector("code").innerText.replace(/^\$ /gm, "")));
    pre.appendChild(b);
  });
  document.querySelectorAll(".install").forEach((box) => {
    const b = box.querySelector(".copy");
    b.addEventListener("click", () => copy(b, box.querySelector("code").innerText));
  });

  // table of contents: highlight the section in view
  const links = [...document.querySelectorAll(".toc a")];
  const byId = new Map(links.map((a) => [a.hash.slice(1), a]));
  const io = new IntersectionObserver((entries) => {
    entries.forEach((e) => {
      if (!e.isIntersecting) return;
      links.forEach((a) => a.classList.remove("on"));
      byId.get(e.target.id)?.classList.add("on");
    });
  }, { rootMargin: "-20% 0px -70% 0px" });
  document.querySelectorAll("main [id]").forEach((el) => byId.has(el.id) && io.observe(el));

  // lightbox
  const lb = document.createElement("div");
  lb.className = "lb"; lb.innerHTML = "<img alt=''><p></p>";
  document.body.appendChild(lb);
  document.querySelectorAll(".shot").forEach((s) => s.addEventListener("click", () => {
    const img = s.querySelector("img");
    lb.querySelector("img").src = img.currentSrc || img.src;
    lb.querySelector("img").alt = img.alt;
    lb.querySelector("p").textContent = img.alt;
    lb.classList.add("open");
  }));
  lb.addEventListener("click", () => lb.classList.remove("open"));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") lb.classList.remove("open"); });

  // tabs
  document.querySelectorAll(".tabs").forEach((t) => {
    const tabs = [...t.querySelectorAll("[role=tab]")];
    const show = (tab) => tabs.forEach((x) => {
      const on = x === tab;
      x.setAttribute("aria-selected", on);
      x.tabIndex = on ? 0 : -1;
      document.getElementById(x.getAttribute("aria-controls")).hidden = !on;
    });
    tabs.forEach((x, i) => {
      x.addEventListener("click", () => show(x));
      x.addEventListener("keydown", (e) => {
        const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (d) { const n = tabs[(i + d + tabs.length) % tabs.length]; show(n); n.focus(); }
      });
    });
  });
})();
