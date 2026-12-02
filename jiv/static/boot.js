// Short boot-sequence overlay, once per browser session. Pure decoration: it never blocks clicks and fades out by itself.
(function () {
  const b = document.getElementById("boot"); if (!b) return;
  let seen = false; try { seen = sessionStorage.getItem("jivBoot") === "1"; sessionStorage.setItem("jivBoot", "1"); } catch (e) { }
  if (seen || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) { b.remove(); return; }
  b.classList.add("run"); setTimeout(() => b.remove(), 2600);
})();
