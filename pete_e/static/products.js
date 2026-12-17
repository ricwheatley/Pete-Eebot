// Label mutations use the same receipt recovery path as meal writes.
// Previews never authorise a write. Pete recalculates again on submission.
function setupFoodProducts({find, scope, state, submit}) {
  const catalogue = find("#catalogue");
  const search = find("#product-search");
  const status = find("#catalogue-status");
  const labelEditor = find("#label-editor");
  const labelForm = find("#label-form");
  const label = labelForm.elements;
  const values = find("#values-form");
  const meal = find("#food-form");
  const portions = find("#portions");
  const override = find("#override");
  const output = find("#portion-total");
  const nutrientNames = [...values.querySelectorAll("input")].map(field => field.name);
  const sources = new WeakMap();
  let products = [];
  let editing = null;
  let choosing = false;
  let target = null;
  let previewTimer;
  let generation = 0;
  let loadNumber = 0;

  for (const button of document.querySelectorAll(".food [data-dismiss]")) {
    button.onclick = () => button.closest("dialog").close();
  }

  function readValues(form) {
    return Object.fromEntries(nutrientNames.map(key => {
      const field = form.elements[key];
      return [key, field.value ? field.valueAsNumber : null];
    }));
  }

  function fill(form, data) {
    for (const key of nutrientNames) form.elements[key].value = data[key] ?? "";
  }

  function node(tag, text) {
    const element = document.createElement(tag);
    element.textContent = text;
    return element;
  }

  function showMatches() {
    const list = find("#product-list");
    list.replaceChildren();
    const query = search.value.toLowerCase().trim();
    const matches = products.filter(({label: item}) => {
      if (/^\d{8,14}$/.test(query)) return item.barcode?.padStart(14, "0") === query.padStart(14, "0");
      const text = [item.brand, item.name, item.barcode, item.pack_size + item.pack_unit].join(" ").toLowerCase();
      return query.split(/\s+/).every(word => text.includes(word));
    });
    status.textContent = products.length ? (matches.length ? "" : "No matching product.")
      : "Add the products you use often. Check each one against its label.";
    for (const product of matches) {
      const item = product.label;
      const card = node("article", "");
      card.append(node("strong", item.brand + " " + item.name),
        node("p", item.pack_size + " " + item.pack_unit + " · " + item.nutrition.estimated_total_calories + " kcal per " + item.basis),
        node("small", "Checked " + item.checked_on + " · " + item.source + " · v" + product.revision));
      const actions = node("div", "");
      actions.className = "food-row";
      const edit = node("button", "View / edit");
      edit.onclick = () => editLabel(product);
      actions.append(edit);
      const use = node("button", choosing ? "Use product" : "Add to meal");
      use.onclick = () => choose(product);
      actions.append(use);
      card.append(actions);
      list.append(card);
    }
  }

  async function open(pick, row = null) {
    const current = ++loadNumber;
    choosing = pick;
    target = row;
    search.value = "";
    products = [];
    find("#product-list").replaceChildren();
    status.textContent = "Loading products…";
    catalogue.showModal();
    try {
      const data = await timedResponse("/console/food/products", {redirect:"error"}, res => res.json());
      if (current !== loadNumber) return;
      if (data.scope !== scope) throw new Error();
      products = data.products;
      showMatches();
    } catch {
      status.textContent = "Couldn’t load your catalogue. Reload Food and try again.";
    }
  }

  function choose(product) {
    catalogue.close();
    if (!choosing) {
      find("#add-food").click();
      target = null;
    }
    const item = product.label;
    const useServing = item.serving_size || item.basis === "serving";
    const ref = {product_id: product.product_id, revision: product.revision};
    const blank = [...portions.children].find(row => !row.querySelector("input").value);
    const replace = target || blank;
    const fields = replace?.querySelectorAll("input,select");
    const units = allowedUnits(item);
    const existing = fields?.[2].value;
    const retain = existing && units.includes(existing) && fields[1].valueAsNumber > 0;
    const name = (item.brand + " " + item.name).slice(0, 100);
    const qty = portion({
      product:ref, name,
      quantity: retain ? fields[1].valueAsNumber : useServing ? 1 : 100,
      unit: retain ? existing : useServing ? "serving" : item.pack_unit,
    },item,replace);
    if (!meal.elements.meal_label.value) meal.elements.meal_label.value = name.slice(0,80);
    review();
    qty.focus();
    qty.select();
  }

  function syncLabel() {
    if (label.basis.value !== "serving") label.basis.value = "100" + label.pack_unit.value;
    find("#serving-unit").textContent = "Serving size (" + label.pack_unit.value + ")";
    label.reference.required = label.source.value !== "pack";
    label.reference.placeholder = label.reference.required ? "Source name or URL" : "Optional pack details";
  }
  label.basis.onchange = () => {
    if (label.basis.value !== "serving") label.pack_unit.value = label.basis.value.slice(3);
    syncLabel();
  };
  label.source.onchange = label.pack_unit.onchange = syncLabel;
  function editLabel(product) {
    editing = product;
    labelForm.reset();
    find("#label-title").textContent = product ? "Update label" : "Add product";
    find("#label-error").textContent = "";
    if (product) {
      for (const [key,value] of Object.entries(product.label)) {
        if (key !== "nutrition") label.namedItem(key).value = value ?? "";
      }
      fill(labelForm, product.label.nutrition);
    } else if (/^\d{8,14}$/.test(search.value)) label.barcode.value = search.value;
    label.checked_on.value = state().today;
    syncLabel();
    labelEditor.showModal();
    labelEditor.scrollTop = 0;
  }
  labelForm.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(labelForm));
    for (const key of nutrientNames) delete data[key];
    data.pack_size = Number(data.pack_size);
    data.serving_size = data.serving_size ? Number(data.serving_size) : null;
    data.serving_name = data.serving_name.trim() || "serving";
    data.barcode = data.barcode.trim() || null;
    data.nutrition = readValues(labelForm);
    submit({action:"product", checked:true, label:data,
      product_id:editing?.product_id ?? null, revision:editing?.revision ?? 0});
  };

  function accepted(data) {
    if (!catalogue.open) return;
    labelEditor.close();
    ++loadNumber;
    products = [data, ...products.filter(p => p.product_id !== data.product_id)];
    search.value = "";
    showMatches();
    status.textContent = "Saved " + data.label.name + " · v" + data.revision;
    catalogue.scrollTop = 0;
    find("#food-error").textContent = "";
  }

  function allowedUnits(item) {
    if (!item.serving_size && item.basis === "serving") return ["serving"];
    const units = [item.pack_unit, item.pack_unit === "g" ? "kg" : "l", "pack"];
    if (item.serving_size) units.unshift("serving");
    return units;
  }

  function amountControls(row) {
    const [name, qty, unit] = row.querySelectorAll("input,select");
    return {name:name.value.trim(), quantity:qty.valueAsNumber, unit:unit.value.trim()};
  }

  function ingredients() {
    return [...portions.children].map(row => ({...amountControls(row), ...sources.get(row)}));
  }

  function portion(item = {}, product = null, replace = null) {
    const row = find("#ingredient").content.firstElementChild.cloneNode(true);
    const [name, qty, unit] = row.querySelectorAll("input");
    const pick = row.querySelector("[data-pick]");
    const nutrition = row.querySelector("[data-portion-values]");
    const info = row.querySelector(".portion-source");
    name.value = item.name || "";
    qty.value = item.quantity ?? "";
    unit.value = item.unit || "";
    if (item.product && product) {
      sources.set(row, {product:item.product});
      const select = document.createElement("select");
      select.setAttribute("aria-label","Unit");
      for (const value of allowedUnits(product)) {
        select.add(new Option(value === "serving" ? product.serving_name : value, value));
      }
      select.value = item.unit;
      unit.replaceWith(select);
      row.classList.add("linked");
      row.prepend(info);
      name.hidden = name.readOnly = true;
      pick.textContent = "Change product";
      nutrition.hidden = true;
      const serving = product.serving_size ? " · " + product.serving_name + " = " + product.serving_size + " " + product.pack_unit : "";
      info.textContent = product.brand + " " + product.name + serving
        + " · Checked " + product.source + " " + product.checked_on + " · v" + item.product.revision;
    } else {
      if (item.estimate) {
        sources.set(row, {estimate:item.estimate});
        info.textContent = "Estimate for " + item.estimate.quantity + " " + item.estimate.unit;
        nutrition.textContent = "Edit nutrition";
        name.readOnly = unit.readOnly = true;
      }
      nutrition.onclick = () => {
        for (const input of [name,qty,unit]) if (!input.reportValidity()) return;
        const basis = item.estimate || amountControls(row);
        find("#values-description").textContent = "Values for " + basis.quantity + " " + basis.unit + " of " + name.value;
        values.reset();
        if (item.estimate) fill(values, item.estimate.nutrition);
        values.onsubmit = event => {
          event.preventDefault();
          const estimate = {quantity:basis.quantity, unit:basis.unit, nutrition:readValues(values)};
          portion({...amountControls(row), estimate}, null, row);
          values.closest("dialog").close();
          review();
        };
        values.closest("dialog").showModal();
      };
    }
    pick.onclick = () => open(true,row);
    row.querySelector("[aria-label='Remove ingredient']").onclick = () => { row.remove(); review(); };
    if (replace) replace.replaceWith(row);
    else portions.append(row);
    return item.product ? qty : name;
  }

  function review(reset = false) {
    clearTimeout(previewTimer);
    const sequence = ++generation;
    const items = ingredients();
    const linked = items.some(i => i.product || i.estimate);
    if (!linked) {
      if (reset !== true && meal.elements.protein_g.readOnly) fill(meal,{});
      override.checked = false;
    }
    const automatic = linked && !override.checked;
    find("#manual-help").hidden = linked;
    find("#override-label").hidden = !linked;
    if (find("#estimate-portions")) {
      find("#estimate-portions").hidden = linked;
      find("#estimate-notes").hidden = linked;
    }
    for (const field of nutrientNames) meal.elements[field].readOnly = automatic;
    for (const line of portions.querySelectorAll(".portion-macros")) line.textContent = "";
    output.textContent = "";
    if (!linked) return;
    if (automatic) fill(meal,{});
    if (items.some(i => !i.product && !i.estimate)) {
      output.textContent = "Link a product or enter nutrition for every ingredient.";
      return;
    }
    output.textContent = "Calculating…";
    previewTimer = setTimeout(async () => {
      try {
        const data = await timedResponse("/console/food/preview", {
          method:"POST", redirect:"error", credentials:"same-origin",
          headers:{"Content-Type":"application/json","X-CSRF-Token":readCookie("peteeebot_csrf") || ""},
          body:JSON.stringify({scope,ingredients:items}),
        }, res => res.json());
        if (sequence !== generation) return;
        if (!data.totals) {
          output.textContent = data.error?.message || "Check quantities and units.";
          return;
        }
        data.breakdown.forEach((part,index) => {
          const n = part.nutrition;
          portions.children[index].querySelector(".portion-macros").textContent =
            n.estimated_total_calories + " kcal · " + n.protein_g + " g protein · " + n.carbs_g + " g carbs · " + n.fat_g + " g fat";
        });
        output.textContent = "From ingredients · " + data.totals.estimated_total_calories + " kcal";
        if (automatic) fill(meal,data.totals);
      } catch {
        if (sequence === generation) output.textContent = "Preview unavailable. Pete will recalculate when saving.";
      }
    }, 300);
  }
  override.onchange = review;
  portions.oninput = review;
  search.oninput = showMatches;
  find("#add-product").onclick = () => open(true);
  find("#new-label").onclick = () => editLabel(null);
  return {open, portion, ingredients, review, accepted};
}
