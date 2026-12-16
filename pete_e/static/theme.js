// Apply the saved palette before the first paint, even on the sign-in page.
(() => {
  const key = "pete.accent";
  const root = document.documentElement;
  const allowed = ["lime", "blue", "coral"];
  try {
    const saved = localStorage.getItem(key);
    if (allowed.includes(saved)) root.dataset.accent = saved;
  } catch {
    // Browser storage may be disabled.
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll('input[name="accent"]').forEach((option) => {
      option.checked = option.value === (root.dataset.accent || "lime");
      option.addEventListener("change", () => {
        root.dataset.accent = option.value;
        window.dispatchEvent(new Event("accentchange"));
        try {
          localStorage.setItem(key, option.value);
        } catch {
          // The current page still uses the chosen palette.
        }
      });
    });
  });
})();
