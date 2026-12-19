(() => {
  const root = document.querySelector("section.talk");
  const find = selector => root.querySelector(selector);
  const {scope, thread, version} = root.dataset;
  const current = {thread_id: thread || crypto.randomUUID(), version: Number(version)};
  const conversations = find("#conversations");
  const confirmClear = find("#confirm-clear");
  const notice = find("#talk-notice");
  const hint = find("#photo-hint");
  const toggleHint = find("#toggle-hint");
  if (toggleHint) {
    const row = find("#photo-hint-row");
    toggleHint.onclick = () => {
      row.hidden = !row.hidden;
      toggleHint.setAttribute("aria-expanded", String(!row.hidden));
      toggleHint.textContent = row.hidden ? "+ Hint" : "Clear";
      if (row.hidden) hint.value = "";
      else hint.focus();
    };
  }
  const check = find("#check");
  const storageKey = "pete-talk-" + scope;
  let pending;
  let busy = false;

  // Some iOS Home Screen launches exclude the status bar from 100dvh even
  // though viewport-fit=cover already places the header under that bar.
  if (navigator.standalone && typeof ResizeObserver !== "undefined") {
    const page = document.documentElement;
    page.classList.add("talk-standalone");
    function fitScreen() {
      const inset = parseFloat(getComputedStyle(page).getPropertyValue("--talk-top-inset"));
      const missing = screen.height - page.getBoundingClientRect().height;
      page.classList.toggle("fill-inset", inset > 0 && innerWidth === screen.width &&
        Math.abs(missing - inset) <= 1);
    }
    fitScreen();
    window.addEventListener("pageshow", fitScreen);
    // Rotation can update the safe area after the window resize. Observe
    // the inset-padded header and the unadjusted viewport, never the tray.
    const sizes = new ResizeObserver(fitScreen);
    sizes.observe(page);
    sizes.observe(document.querySelector(".topbar"), {box: "border-box"});
  }

  function remember(id) {
    pending = id;
    try {
      if (id) sessionStorage.setItem(storageKey,id);
      else sessionStorage.removeItem(storageKey);
    } catch { /* In-memory ID remains available. */ }
  }

  function lock(value) {
    busy = value;
    for (const area of root.querySelectorAll("header,footer,#thread")) area.inert = value || Boolean(pending);
    check.hidden = value || !pending;
  }

  async function post(command,timeout=15000) {
    return timedResponse("/console/talk", {
      method:"POST", credentials:"same-origin", redirect:"error",
      headers:{"Content-Type":"application/json","X-CSRF-Token":readCookie("peteeebot_csrf") || ""},
      body:JSON.stringify({...command,scope})
    }, async response => [response.status,await response.json()],timeout);
  }

  function verified(data,id) {
    return data.event_id === id && data.answer?.text && data.position > 0 &&
      /^[a-f0-9-]{36}$/.test(data.thread_id);
  }

  function openThread(data) {
    remember(null);
    location.replace("/console/talk?thread="+encodeURIComponent(data.thread_id));
  }

  async function recover() {
    if (!pending || busy) return;
    lock(true);
    notice.textContent = "Checking your last reply…";
    try {
      const [status,data] = await post({action:"check",event_id:pending});
      if (status===200 && verified(data,pending)) return openThread(data);
      if (status===404) {
        remember(null);
        notice.textContent = "No reply found. Check your conversation and Food before logging again.";
        lock(false);
        return;
      }
    } catch { /* Only retry the read on explicit request. */ }
    notice.textContent = "I can’t verify the reply yet. Check again before logging anything twice.";
    lock(false);
  }

  async function send(action,text="",file=null) {
    if (busy || pending) return;
    if (navigator.onLine === false) {
      notice.textContent = "Offline. Nothing sent. Reconnect before sending.";
      return;
    }
    lock(true);
    const command = {action,...current,event_id:crypto.randomUUID(),text};
    if (file) {
      notice.textContent = "Preparing photo…";
      try {
        command.jpeg = await prepareFoodPhoto(file);
        if (!command.jpeg) throw new Error();
        if (hint.value.trim()) command.photo_hint = hint.value.trim();
        hint.value = "";
      } catch {
        notice.textContent = "Couldn’t read this photo. Nothing sent. Try a JPEG under 16 MB.";
        lock(false);
        return;
      }
    }
    remember(command.event_id);
    notice.textContent = file ? "Estimating portions…" : "Pete is checking…";
    try {
      const [status,data] = await post(command,75000);
      if (status===200 && verified(data,pending) && data.thread_id===current.thread_id &&
          data.position===current.version+1) return openThread(data);
      if (status>=400 && status<500 && data.error) {
        remember(null);
        notice.textContent = data.error.message || "Check your message or reload the conversation.";
        lock(false);
        return;
      }
    } catch { /* Resolve the ID below. Never automatically replay a send. */ }
    lock(false);
    await recover();
  }

  find("#history").onclick = () => conversations.showModal();
  root.querySelectorAll("[data-dismiss]").forEach(button => {
    button.onclick = () => button.closest("dialog").close();
  });
  async function saveSetting(event) {
    const select = event.target;
    const value = select.value || null;
    const key = select.id;
    const action = key === "detail" ? "preference" : "focus";
    select.disabled = true;
    const result = find("#pref-result");
    result.textContent = "Saving…";
    try {
      const [status,data] = await post({action,[key]:value});
      if (status!==200 || data[key]!==value) throw new Error();
      select.dataset.confirmed = select.value;
      result.textContent = value ? "Preference saved." : "Preference removed.";
    } catch {
      select.value = select.dataset.confirmed ?? select.querySelector("option[selected]")?.value ?? "";
      result.textContent = "Preference unverified. Reload to check.";
    } finally { select.disabled = false; }
  }
  find("#detail").onchange = saveSetting;
  find("#focus").onchange = saveSetting;
  if (find("#remove")) {
    find("#remove").onclick = () => confirmClear.showModal();
    find("#clear").onclick = async () => {
      if (busy || pending) return;
      lock(true);
      try {
        const [status,data] = await post({action:"clear",...current,confirmation:"CLEAR TALK"});
        if (status===200 && data.cleared) return location.replace("/console/talk?new=1");
        notice.textContent = data.error?.message || "Couldn’t clear this conversation.";
      } catch { notice.textContent = "Reload History to check whether the conversation was cleared."; }
      confirmClear.close();
      conversations.close();
      lock(false);
    };
  }
  if (find("#compose")) {
    const input = find("#message");
    find("#compose").onsubmit = event => {
      event.preventDefault();
      if (input.value.trim()) send("send",input.value.trim());
    };
    root.querySelectorAll("[data-meal-action]").forEach(button => {
      button.onclick = () => send(button.dataset.mealAction);
    });
    root.querySelectorAll("[data-ask]").forEach(button => {
      button.onclick = () => send("send",button.dataset.ask);
    });
    root.querySelectorAll("[data-pick]").forEach(button => {
      const input = find("#"+button.dataset.pick);
      button.onclick = () => input.click();
      input.onchange = () => {
        const file = input.files[0];
        input.value = "";
        if (file) send(input.id,"",file);
      };
    });
  }
  root.querySelectorAll("[data-recover]").forEach(button => {
    button.onclick = () => { remember(button.dataset.recover); recover(); };
  });
  check.onclick = recover;
  try { pending = sessionStorage.getItem(storageKey); } catch { /* Optional. */ }
  if (pending) recover();
  const messages = find("#thread");
  if (thread) messages.scrollTop = messages.scrollHeight;
})();
