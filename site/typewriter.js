/**
 * Types a text into a node, waits, erases it and types the next one.
 * next() gives [text, ms], where ms runs from the first letter typed to the last one erased.
 * There is only ever one timer. It stops while the page is out of sight, and for good when the returned function is called.
 * With reduced motion the texts change whole, or not at all when `still` is set.
 */
export function typewriter(node, next, { type = 45, erase = 22, still = false } = {}) {
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const listeners = new AbortController();
  let timer, text, ms, end;

  const then = (wait, step) => { timer = setTimeout(step, Math.max(0, wait)); };
  const show = (length) => {
    node.textContent = text.slice(0, length);
    node.classList.toggle("typing", length < text.length);
  };
  const take = () => { [text, ms] = next(); end = performance.now() + ms; };
  const hold = () => {
    show(text.length);
    if (!calm.matches) then(end - performance.now() - text.length * erase, () => rub(text.length - 1));
    else if (!still) then(end - performance.now(), () => { take(); hold(); });
  };
  const write = (length) => { if (length >= text.length) hold(); else { show(length); then(type, () => write(length + 1)); } };
  const rub = (length) => { show(length); then(erase, () => { if (length > 0) rub(length - 1); else { take(); write(1); } }); };

  // Coming back to the page shows the current text in full and starts its wait again.
  const restart = () => {
    clearTimeout(timer);
    if (document.hidden) return;
    end = performance.now() + ms;
    hold();
  };
  document.addEventListener("visibilitychange", restart, { signal: listeners.signal });
  calm.addEventListener("change", restart, { signal: listeners.signal });

  take();
  if (calm.matches || node.textContent === text) hold(); else write(1);
  return () => { clearTimeout(timer); listeners.abort(); };
}
