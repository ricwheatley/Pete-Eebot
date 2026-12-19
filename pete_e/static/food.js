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
  let uploadIssue = "";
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
    find("#delete-meal").hidden = !entry;
    if (entry) find("#delete-target").textContent =
      (entry.meal_label || "Meal") + " · " + food.date + " at " + entry.time + " · " + entry.calories_est + " kcal";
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

  // Both the synthetic checks and real photos follow the same authenticated path.
  // Keep the HTTP status even if an intermediary sends an empty or HTML response.
  async function postFood(body, estimate) {
    return timedResponse(estimate ? "/console/food/estimate" : "/console/food", {
      method: "POST", redirect: "error", credentials: "same-origin",
      headers: {"Content-Type":"application/json", "X-CSRF-Token": readCookie("peteeebot_csrf") || ""},
      body
    }, async response => {
      const data = await response.json().catch(() => null);
      return [response.status, data];
    }, estimate ? 75000 : 15000);
  }

  function failureReason(status, error) {
    if (status === 413) return "Upload too large (HTTP 413)";
    if (status === 401 || status === 403) return "Check your sign-in (HTTP " + status + ")";
    if (status) return "Unexpected response (HTTP " + status + ")";
    return error?.name === "AbortError" ? "Timed out" : "Connection interrupted";
  }

  async function testUpload(button) {
    const result = find("#upload-result");
    if (navigator.onLine === false) {
      result.textContent = "Reconnect before testing.";
      return;
    }
    button.disabled = true;
    result.textContent = "";
    try {
      for (const size of [4, 224]) {
        const test = {action:"upload_check", scope, event_id:crypto.randomUUID(), padding:""};
        // Only ASCII, so the character count equals the JSON byte length.
        test.padding = "A".repeat(size * 1024 - JSON.stringify(test).length);
        const body = JSON.stringify(test);
        const line = document.createElement("p");
        result.append(line);
        const label = size + " KiB · ";
        line.textContent = label + "Checking…";
        try {
          const [status, data] = await postFood(body, true);
          if (status !== 200 || data?.event_id !== test.event_id ||
              data.action !== test.action || data.bytes !== body.length) {
            line.textContent = label + failureReason(status);
            break;
          }
          line.textContent = label + "Received by Pete";
        } catch (error) {
          line.textContent = label + failureReason(null, error);
          break;
        }
      }
    } finally {
      button.disabled = false;
    }
  }

  async function submit(command) {
    if (busy || (pending && command.action !== "check")) return;
    if (navigator.onLine === false && command.action !== "check") {
      const offline = "Offline. Nothing sent. Reconnect before saving.";
      if (editor.open) find("#food-error").textContent = offline;
      else if (find("#label-editor").open) find("#label-error").textContent = offline;
      else announce(offline);
      return;
    }
    busy = true;
    const checking = command.action === "check";
    const product = command.action === "product";
    const estimating = command.action === "estimate";
    const adjusting = command.action === "photo_portion";
    const photo = Boolean(command.jpeg) || adjusting;
    const expected = estimating ? "add" : adjusting ? "amend" : command.action;
    let reconcile = false;
    if (!checking) uploadIssue = "";
    const event = checking ? pending : crypto.randomUUID();
    let responseStatus;
    const body = JSON.stringify({...command, event_id:event, scope});
    const size = command.jpeg ? Math.ceil(body.length / 1024) : 0;
    remember(event);
    check.hidden = true;
    find("#food-save").disabled = true;
    find("#food-view").inert = true;
    find(product ? "#label-error" : "#food-error").textContent = "Saving…";
    find("#label-form").inert = product;
    if (checking || photo) {
      progress(checking ? "Checking receipt…" : adjusting ? "Updating portion…" : "Sending photo · " + size + " KiB…");
    } else {
      notice.textContent = estimating ? "Estimating portions…" : "Saving…";
    }
    const waitNotice = size ? window.setTimeout(
      () => progress("Waiting for Pete to confirm your meal…"), 3500
    ) : undefined;
    try {
      const [status, data] = await postFood(body, estimating);
      window.clearTimeout(waitNotice);
      responseStatus = status;
      if (status >= 400 && status < 500 && data?.error?.code && data.error.correlation_id) {
        if (checking && (status !== 404 || data.error.code !== "not_found")) throw new Error();
        remember(null);
        const message = checking
          ? (uploadIssue ? uploadIssue + " " : "") + "No receipt found. Check the diary before logging again."
          : data.error.message || "Check your details and try again.";
        if (product && find("#label-editor").open) {
          notice.textContent = "";
          find("#label-error").textContent = message;
        } else if (editor.open) {
          notice.textContent = "";
          find("#food-error").textContent = message;
        } else announce(message);
        if (checking || status === 409) {
          try { await refresh(); }
          catch { announce(message + " Reload to see the latest diary."); }
        }
        if (checking && uploadIssue && find("#upload-help")) {
          const help = document.createElement("button");
          help.type = "button";
          help.textContent = "Check photo uploads";
          help.onclick = () => {
            const panel = find("#upload-help");
            if (!panel) return;
            panel.open = true;
            find("#test-upload").focus();
            panel.scrollIntoView({block:"center"});
          };
          notice.append(document.createElement("br"), help);
        }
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
      if (data.action === "delete" || data.action === "restore") {
        if (status !== 200 || data.event_id !== event || !data.meal?.meal_label ||
            !Number.isSafeInteger(data.log_id) || !/^[a-f0-9]{64}$/.test(data.revision) ||
            (!checking && (data.action !== expected || data.log_id !== command.log_id ||
                           data.revision === command.revision))) throw new Error();
        remember(null);
        const removed = data.action === "delete";
        announce((removed ? "Deleted " : "Restored ") + data.meal.meal_label + " · " + data.local_date);
        if (removed) {
          const undo = document.createElement("button");
          undo.type = "button";
          undo.textContent = "Undo";
          undo.onclick = () => submit({action:"restore", log_id:data.log_id, revision:data.revision});
          notice.append(undo);
        }
        try { await refresh(); }
        catch { notice.append(" Reload to see the latest totals."); }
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
    } catch (error) {
      if (size) uploadIssue = "Photo · " + size + " KiB · " + failureReason(responseStatus, error) + ".";
      find("#label-editor").close();
      find("#catalogue").close();
      editor.close();
      // One read after an uncertain photo action. Never resend the image or amendment.
      reconcile = photo && Boolean(pending);
      if (!reconcile) {
        check.hidden = false;
        announce((uploadIssue ? uploadIssue + " " : "") + "Couldn’t verify this action. Check its receipt before logging again.");
      }
    } finally {
      window.clearTimeout(waitNotice);
      busy = false;
      notice.removeAttribute("data-loading");
      find("#food-save").disabled = false;
      find("#label-form").inert = false;
      find("#food-view").inert = Boolean(pending);
    }
    if (reconcile) return submit({action:"check"});
  }

  async function analysePhoto(input) {
    const file = input.files[0];
    input.value = "";
    if (!file || busy || pending) return;
    if (navigator.onLine === false) return announce("Offline. Nothing sent. Choose the photo again when connected.");
    const hint = find("#photo-hint");
    const description = hint.value.trim();
    busy = true;
    find("#food-view").inert = true;
    progress("Preparing photo…");
    let jpeg;
    try {
      jpeg = await prepareFoodPhoto(file);
      if (!jpeg) throw new Error();
    } catch {
      announce("Couldn’t read this photo. Nothing sent. Try another photo or a JPEG under 16 MB.");
      return;
    } finally {
      busy = false;
      notice.removeAttribute("data-loading");
      find("#food-view").inert = false;
    }
    notice.removeAttribute("data-loading");
    // Only the dedicated hint accompanies this photo. Describe is a separate meal.
    hint.value = "";
    return submit(description ? {action:"estimate", jpeg, description} : {action:"estimate", jpeg});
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
  const confirmDelete = find("#confirm-delete");
  find("#delete-meal").onclick = () => {
    if (!busy && !pending && draft.action === "amend") confirmDelete.showModal();
  };
  find("#keep-meal").onclick = () => confirmDelete.close();
  find("#confirm-meal").onclick = () => {
    if (busy || pending || !confirmDelete.open || draft.action !== "amend") return;
    confirmDelete.close();
    editor.close();
    submit({action:"delete", confirmation:"DELETE MEAL", log_id:draft.log_id, revision:draft.revision});
  };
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
    if (button.id === "test-upload") return testUpload(button);
    if (button.hasAttribute("data-restore")) {
      const item = state().deleted[button.dataset.restore];
      return submit({action:"restore", log_id:item.id, revision:item.revision});
    }
    if (button.dataset.percent) {
      const {logId,revision} = button.closest(".photo-adjust").dataset;
      return submit({action:"photo_portion", log_id:Number(logId), revision,
        percent:Number(button.dataset.percent)});
    }
    if (button.id === "add-brew") return submit({action:"add", meal:state().brew});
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
})();
