(() => {
  const root = document.querySelector(".food");
  const find = selector => root.querySelector(selector);
  const form = find("#food-form");
  const editor = find("#food-editor");
  const check = find("#check-receipt");
  const notice = find("#food-status");
  const portions = find("#portions");
  const state = () => JSON.parse(find("#food-state").content.textContent);
  const scope = state().scope;
  const storageKey = "pete-food-" + scope;
  let pending = null;
  let busy = false;
  let draft;

  function remember(id) {
    pending = id;
    check.hidden = !id;
    try {
      if (id) sessionStorage.setItem(storageKey, id);
      else sessionStorage.removeItem(storageKey);
    } catch { /* Private browsing still has the in-memory receipt ID. */ }
  }

  const products = setupFoodProducts({find, scope, state, submit});
  const portion = products.portion;

  function edit(button) {
    const food = state();
    const slot = button.dataset.edit;
    const entry = food.entries[button.dataset.correct];
    const saved = food.saved[slot];
    const meal = entry || saved?.meal || {};
    draft = entry ? {action: "amend", log_id: entry.id, revision: entry.revision}
      : slot ? {action: "save", slot, version: saved?.version || 0} : {action: "add"};
    find("#editor-title").textContent = entry ? "Correct meal" : slot ? "Usual " + slot : "Add a meal";
    find("#food-save").textContent = entry ? "Save correction" : slot ? "Save " + slot : "Log meal";
    find("#half-portion").hidden = !entry;
    find("#food-error").textContent = "";
    form.reset();
    if (find("#estimate-notes")) find("#estimate-notes").textContent = "Sends the ingredient list to OpenAI. You can override the estimate.";
    portions.replaceChildren();
    for (const input of form.querySelectorAll("[name]")) {
      if (meal[input.name] != null) input.value = meal[input.name];
    }
    find("#override").checked = Boolean(meal.override);
    (meal.ingredients || []).forEach((item, index) => portion(item, meal.breakdown?.[index]?.label));
    if (slot && !saved) portion();
    products.review(true);
    editor.showModal();
    editor.scrollTop = 0;
  }

  function readMeal() {
    const meal = {ingredients: products.ingredients(), override:find("#override").checked};
    for (const input of form.querySelectorAll("[name]")) {
      meal[input.name] = input.type === "number" ? (input.value === "" ? null : input.valueAsNumber) : input.value.trim();
    }
    return meal;
  }

  async function refresh() {
    const html = await timedResponse(location.href, {redirect: "error"}, async response => {
      if (!response.ok) throw new Error();
      return response.text();
    });
    const next = new DOMParser().parseFromString(html, "text/html").querySelector("#food-view");
    if (next?.dataset.scope !== scope) throw new Error();
    find("#food-view").replaceWith(next);
  }

  function announce(text) {
    notice.textContent = text;
    if (text) window.scrollTo(0, 0);
  }

  function progress(message) {
    notice.setAttribute("data-loading", "");
    announce(message);
  }

  function photoReceipt(data) {
    const meal = data.meal;
    const verb = data.action === "add" ? "Logged" : "Updated";
    const text = (tag, value) => {
      const element = document.createElement(tag);
      element.textContent = value;
      return element;
    };
    // Use only the committed receipt. The provider cannot supply this status.
    const title = text("div", "✓ " + verb + " · Photo estimate");
    title.className = "receipt-title";
    const grams = value => Number(value.toFixed(1)) + " g";
    const macros = grams(meal.protein_g) + " protein · " + grams(meal.carbs_g)
      + " carbs · " + grams(meal.fat_g) + " fat";
    const details = document.createElement("details");
    details.append(text("summary", "Estimated portions"));
    for (const item of meal.ingredients) {
      details.append(text("p", item.name + " · " + Number(item.quantity.toFixed(2)) + " g"));
    }
    notice.replaceChildren(title, text("strong", meal.meal_label + " · ≈" + Math.round(meal.calories_est) + " kcal"),
      text("p", macros));
    if (meal.estimate?.assumptions) notice.append(text("p", meal.estimate.assumptions));
    notice.append(details);
    const dismiss = text("button", "×");
    dismiss.setAttribute("aria-label", "Dismiss receipt");
    dismiss.type = "button";
    dismiss.onclick = () => {
      notice.replaceChildren();
      find('[data-photo="camera"]')?.focus({preventScroll:true});
    };
    title.append(dismiss);
    window.scrollTo(0, 0);
  }

  function showAdjustments(data) {
    if (!notice.querySelector(".receipt-title")) return;
    const controls = [...root.querySelectorAll("#food-view .photo-adjust")].find(row =>
      row.dataset.logId === String(data.log_id) && row.dataset.revision === data.revision);
    if (!controls) return;
    const adjustments = controls.cloneNode(true);
    const editButton = controls.closest("article").querySelector("[data-correct]");
    const row = document.createElement("div");
    row.className = "food-row";
    const change = editButton.cloneNode(true);
    change.onclick = () => { if (!busy && !pending) edit(editButton); };
    change.removeAttribute("data-correct");
    row.append(notice.querySelector("details"), change);
    notice.append(row, adjustments);
  }

  async function submit(command) {
    if (busy || (pending && command.action !== "check")) return;
    busy = true;
    const checking = command.action === "check";
    const product = command.action === "product";
    const estimating = command.action === "estimate";
    const adjusting = command.action === "photo_portion";
    const photo = Boolean(command.jpeg) || adjusting;
    const expected = estimating ? "add" : adjusting ? "amend" : command.action;
    let reconcile = false;
    const event = checking ? pending : crypto.randomUUID();
    remember(event);
    check.hidden = true;
    find("#food-save").disabled = true;
    find("#food-view").inert = true;
    find(product ? "#label-error" : "#food-error").textContent = "Saving…";
    find("#label-form").inert = product;
    if (checking || photo) {
      progress(checking ? "Checking receipt…" : adjusting ? "Updating portion…" : "Estimating your meal…");
    } else {
      notice.textContent = estimating ? "Estimating portions…" : "Saving…";
    }
    try {
      const token = readCookie("peteeebot_csrf");
      const [status, data] = await timedResponse(estimating ? "/console/food/estimate" : "/console/food", {
        method: "POST", redirect: "error", credentials: "same-origin",
        headers: {"Content-Type":"application/json", "X-CSRF-Token": token || ""},
        body: JSON.stringify({...command, event_id: event, scope})
      }, async response => [response.status, await response.json()], estimating ? 75000 : 15000);

      if (status >= 400 && status < 500 && data.error) {
        if (checking && status !== 404) throw new Error();
        remember(null);
        const message = checking ? "No receipt found. Check the diary before logging again."
          : data.error.message || "Check your details and try again.";
        if (product && find("#label-editor").open) {
          notice.textContent = "";
          find("#label-error").textContent = message;
        } else if (editor.open) {
          notice.textContent = "";
          find("#food-error").textContent = message;
        } else announce(message);
        if (checking || status === 409) await refresh().catch(() => {});
        return;
      }
      if (status === 200 && data.event_id === event && (checking || product) && data.action === "product"
          && data.product_id && data.revision && data.label?.name) {
        remember(null);
        notice.textContent = "";
        if (find("#catalogue").open) products.accepted(data);
        else announce("Saved product · " + data.label.name);
        return;
      }
      const photoResult = data.meal?.estimate?.source === "photo_estimate" || Boolean(data.meal?.photo_percent);
      if (status !== 200 || data.event_id !== event || (!checking && data.action !== expected)
          || (photo && !photoResult)
          || (photoResult && (!["add","amend"].includes(data.action)
              || ![data.meal.calories_est, data.meal.protein_g, data.meal.carbs_g, data.meal.fat_g].every(Number.isFinite)
              || !Array.isArray(data.meal.ingredients) || !data.meal.ingredients.length
              || !data.meal.ingredients.every(item => item.name && Number.isFinite(item.quantity))))
          || (adjusting && (data.log_id !== command.log_id || data.meal?.photo_percent !== command.percent))
          || !data.meal?.meal_label || (data.action !== "save" && !(data.log_id && data.revision))) {
        throw new Error();
      }
      remember(null);
      editor.close();
      notice.removeAttribute("data-loading");
      if (photoResult) {
        photoReceipt(data);
        try {
          await refresh();
          showAdjustments(data);
        } catch {
          if (notice.firstChild) notice.append(" Reload to see the latest totals.");
        }
        return;
      }
      const verb = data.action === "save" ? "Saved " : data.action === "amend" ? "Updated " : "Logged ";
      const estimate = data.meal.estimate;
      const details = estimate ? " · " + data.meal.protein_g + " g protein · " + data.meal.carbs_g + " g carbs · " + data.meal.fat_g + " g fat. Estimated " + data.meal.ingredients.map(i => i.quantity + " g " + i.name).join(", ")
        + ". " + estimate.assumptions : "";
      const text = verb + data.meal.meal_label + " · " + data.meal.calories_est + " kcal" + details;
      announce(text);
      try { await refresh(); }
      catch { announce(text + ". Reload to see the latest totals."); }
    } catch {
      find("#label-editor").close();
      find("#catalogue").close();
      editor.close();
      // One read after an uncertain photo action. Never resend the image or amendment.
      reconcile = photo && Boolean(pending);
      if (!reconcile) {
        check.hidden = false;
        announce("Couldn’t verify this action. Check its receipt before logging again.");
      }
    } finally {
      busy = false;
      notice.removeAttribute("data-loading");
      find("#food-save").disabled = false;
      find("#label-form").inert = false;
      find("#food-view").inert = Boolean(pending);
    }
    if (reconcile) return submit({action:"check"});
  }

  async function preparePhoto(file) {
    if (!file.size || file.size > 16 * 1024 * 1024 || !file.type.startsWith("image/")) throw new Error();
    const bitmap = await createImageBitmap(file);
    const canvas = document.createElement("canvas");
    try {
      const scale = Math.min(1, 1536 / Math.max(bitmap.width, bitmap.height));
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.85));
      if (!blob || blob.type !== "image/jpeg" || !blob.size || blob.size > 3 * 1024 * 1024) throw new Error();
      return await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = reader.onabort = reject;
        reader.onload = () => resolve(reader.result.split(",")[1]);
        reader.readAsDataURL(blob);
      });
    } finally {
      bitmap.close();
      canvas.width = canvas.height = 0;
    }
  }

  async function analysePhoto(input) {
    const file = input.files[0];
    input.value = "";
    if (!file || busy || pending) return;
    busy = true;
    find("#food-view").inert = true;
    progress("Preparing photo…");
    let jpeg;
    try {
      jpeg = await preparePhoto(file);
      if (!jpeg) throw new Error();
    } catch {
      announce("Couldn’t read this photo. Nothing sent. Try another photo or a JPEG under 16 MB.");
      return;
    } finally {
      busy = false;
      notice.removeAttribute("data-loading");
      find("#food-view").inert = false;
    }
    // An unfinished text draft is a separate meal and must not accompany a photo.
    return submit({action:"estimate", jpeg});
  }

  const suggest = find("#estimate-portions");
  if (suggest) suggest.onclick = async () => {
    if (suggest.hidden) return;
    if (busy || !portions.children.length) {
      find("#food-error").textContent = "Add your ingredients first.";
      return;
    }
    for (const field of portions.querySelectorAll("input")) if (!field.reportValidity()) return;
    const description = readMeal().ingredients.map(i => i.quantity + " " + i.unit + " " + i.name).join(", ");
    busy = true;
    form.inert = true;
    find("#estimate-notes").textContent = "Estimating…";
    try {
      const data = await timedResponse("/console/food/estimate", {
        method: "POST", redirect: "error", credentials: "same-origin",
        headers: {"Content-Type":"application/json", "X-CSRF-Token": readCookie("peteeebot_csrf") || ""},
        body: JSON.stringify({description, scope, action:"suggest", event_id:crypto.randomUUID()})
      }, response => response.json(), 75000);
      if (!data.meal) throw new Error();
      for (const field of ["protein_g","carbs_g","fat_g","confidence"]) form.elements[field].value = data.meal[field];
      form.elements.estimated_total_calories.value = "";
      find("#estimate-notes").textContent = "Estimated · " + data.assumptions;
    } catch {
      find("#estimate-notes").textContent = "Estimate unavailable. Enter the totals manually.";
    } finally {
      form.inert = false;
      busy = false;
    }
  };

  check.onclick = () => submit({action:"check"});
  find("#add-portion").onclick = () => { portion().focus(); products.review(); };
  find("[data-close]").onclick = () => editor.close();
  find("#half-portion").onclick = () => {
    for (const field of form.querySelectorAll("input[type=number]")) {
      if (!field.value || field.readOnly) continue;
      field.value = portions.contains(field) ? field.valueAsNumber / 2 : Math.round(field.valueAsNumber * 50) / 100;
    }
    products.review();
  };
  root.addEventListener("change", event => {
    if (event.target.type === "file") return analysePhoto(event.target);
    if (event.target.matches(".food-title input[type=date]") && event.target.value && event.target.validity.valid) {
      location.assign("?day=" + encodeURIComponent(event.target.value));
    }
  });
  root.addEventListener("click", event => {
    const button = event.target.closest("#food-view button, #food-status [data-percent]");
    if (!button || busy || pending) return;
    if (button.dataset.percent) {
      const {logId,revision} = button.closest(".photo-adjust").dataset;
      return submit({action:"photo_portion", log_id:Number(logId), revision,
        percent:Number(button.dataset.percent)});
    }
    if (button.id === "open-products") return products.open(false);
    if (button.dataset.photo) return find("#" + button.dataset.photo).click();
    if (button.id === "show-description") {
      const panel = find("#meal-text");
      panel.hidden = !panel.hidden;
      button.setAttribute("aria-expanded", String(!panel.hidden));
      if (!panel.hidden) find("#description").focus();
      return;
    }
    if (button.id === "describe-meal") {
      const description = find("#description").value.trim();
      if (!description) return find("#description").focus();
      return submit({action:"estimate", description});
    }
    if (button.dataset.log) {
      submit({action:"log", slot:button.dataset.log, version:Number(button.dataset.version)});
    } else edit(button);
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    submit({...draft,meal:readMeal()});
  });
  // Persist only the opaque ID. Recover by reading the receipt, never replay a write.
  try { pending = sessionStorage.getItem(storageKey); } catch { /* Optional storage. */ }
  if (pending) submit({action:"check"});
  window.addEventListener("pageshow", event => {
    if (event.persisted) location.reload();
  });
})();
