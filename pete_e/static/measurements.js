(() => {
  const form = document.querySelector("#measurements");
  const date = document.querySelector("#measurement-date");
  const equation = form.querySelector("#equation");
  const age = form.querySelector("#measure-age");
  const button = form.querySelector("button");
  const status = form.querySelector("#measurement-status");
  const folds = [...form.querySelectorAll("[data-fold]")];
  const path = "/console/measurements?day=";
  const revision = Number(form.dataset.revision);

  function updateSites() {
    form.querySelector("#callipers").hidden = !equation.value;
    for (const input of folds) {
      input.disabled = !input.dataset.equations.split(" ").includes(equation.value);
      input.parentElement.hidden = input.disabled;
    }
    if (age) age.disabled = !equation.value;
  }
  window.addEventListener("pageshow", () => {
    date.value = form.dataset.date;
    updateSites();
  });
  updateSites();
  equation.addEventListener("change", updateSites);
  date.addEventListener("change", () => {
    if (date.reportValidity() && date.value !== form.dataset.date) location.assign(path + date.value);
  });
  form.addEventListener("invalid", event => {
    const details = event.target.closest("details");
    if (details) details.open = true;
  }, true);
  function values(inputs, key) {
    return Object.fromEntries([...inputs].filter(i => !i.disabled && i.value !== "")
      .map(i => [i.dataset[key], i.valueAsNumber]));
  }
  button.disabled = false;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled || !date.reportValidity() || date.value !== form.dataset.date) return;
    const tape = values(form.querySelectorAll("[data-tape]"), "tape");
    const sites = values(folds, "fold");
    const count = Object.keys(sites).length;
    if (count && (count !== 3 || (age && !age.value))) {
      status.textContent = "Enter all three skinfolds and age for the estimate.";
      return;
    }
    if (!count && !Object.keys(tape).length) {
      status.textContent = "Add a tape measurement or three skinfolds first.";
      return;
    }
    const data = {
      scope: form.dataset.scope, day: date.value, revision, event_id: crypto.randomUUID(),
      tape_cm: tape, skinfolds_mm: sites, equation: count ? equation.value : null,
      age_years: count && age ? age.valueAsNumber : null
    };
    button.disabled = true;
    form.inert = true;
    date.disabled = true;
    status.textContent = "";
    const label = button.textContent;
    button.textContent = "Saving…";
    try {
      const [code, receipt] = await timedResponse("/console/measurements", {
        method: "POST", credentials: "same-origin", redirect: "error",
        headers: {"Content-Type":"application/json", "X-CSRF-Token":readCookie("peteeebot_csrf") || ""},
        body: JSON.stringify(data)
      }, async response => [response.status, await response.json()]);
      if (code === 200 && receipt.day === data.day && receipt.revision === revision + 1) {
        location.replace(path + receipt.day);
        return;
      }
      if (code < 400 || code >= 500 || !receipt.error?.message) throw new Error();
      status.textContent = receipt.error.message;
    } catch {
      status.textContent = "Couldn’t verify the save. Reload to check this date before trying again.";
    }
    button.textContent = label;
    form.inert = date.disabled = button.disabled = false;
  });
})();
