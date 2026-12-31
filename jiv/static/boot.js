// Jiv 1.18.0: ~1.5s startup boot sequence, skippable on click/keypress, respects reduced motion & reduce_effects.
(function () {
  const b = document.getElementById('boot'); if (!b) return;
  let seen = false; try { seen = sessionStorage.getItem('jivBoot') === '1'; sessionStorage.setItem('jivBoot', '1'); } catch (e) {}
  const reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (seen || reduced || document.documentElement.dataset.reduceEffects === '1') { b.remove(); return; }
  let done = false;
  function finish() { if (done) return; done = true; b.remove(); document.removeEventListener('keydown', finish); }
  b.style.pointerEvents = 'auto';
  b.addEventListener('click', finish, { once: true });
  document.addEventListener('keydown', finish, { once: true });
  b.classList.add('run');
  setTimeout(finish, 1500);
})();
