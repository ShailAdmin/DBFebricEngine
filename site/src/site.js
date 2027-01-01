{
  const $ = (s) => document.querySelector(s), all = (s) => [...document.querySelectorAll(s)];

  // In the test version there is no domain yet, so each app is on another port of this same server.
  const { app, appPort, scan, scanPort } = document.documentElement.dataset;
  const move = (app, appPort) => {
    const here = `http://${location.hostname}:${appPort}`;
    all(`a[href^="${app}"]`).forEach((a) => { a.href = here + a.getAttribute("href").slice(app.length); });
    all(`form[action^="${app}"]`).forEach((f) => { f.action = here + f.getAttribute("action").slice(app.length); });
  };
  if (appPort) move(app, appPort);
  if (scanPort) move(scan, scanPort);

  const nav = $("#nav"), menu = $(".menu");
  const setMenu = (open) => { nav.classList.toggle("open", open); menu.setAttribute("aria-expanded", open); };
  menu.onclick = () => setMenu(!nav.classList.contains("open"));
  const drops = all(".drop");
  const shut = (but) => drops.forEach((d) => { if (d !== but) d.open = false; });
  nav.onclick = (e) => { if (e.target.closest("a")) { setMenu(false); shut(); } };
  drops.forEach((d) => { d.ontoggle = () => { if (d.open) shut(d); }; });
  addEventListener("click", (e) => { if (!e.target.closest(".drop")) shut(); });
  addEventListener("focusin", (e) => { if (!e.target.closest(".drop")) shut(); });
  addEventListener("keydown", (e) => {
    const open = e.key === "Escape" && drops.find((d) => d.open);
    if (open) { open.open = false; open.firstElementChild.focus(); } else if (e.key === "Escape" && nav.classList.contains("open")) { setMenu(false); menu.focus(); }
  });

  // The example at the top. Every name and value here is fixed text from this file.
  if ($("#loom")) {
    const engines = ["PostgreSQL", "MySQL", "MariaDB", "SQL Server", "Oracle", "IBM Db2", "MongoDB", "Cassandra", "CockroachDB", "ClickHouse"];
    // source column, sample value, target column, value in the target, place in the target, JSON value
    const columns = [
      ["id", "7", "customer_key", "7", 0, "7"],
      ["full_name", "Asha Rao", "customer_name", "Asha Rao", 2, '"Asha Rao"'],
      ["email", "asha@example.com", "email_masked", "a***@example.com", 1, '"a***@example.com"'],
      ["city", "Pune", "city", "Pune", 3, '"Pune"'],
      ["newsletter", "true", "opted_in", "true", 5, "true"],
      ["joined_at", "2026-04-02", "member_since", "2026-04-02", 4, '"2026-04-02"'],
      ["notes", "Call after 5", "remarks", "Call after 5", 6, '"Call after 5"'],
    ];
    const on = columns.map((c) => c[0] !== "notes");
    let mode = "table";
    const pick = (el, chosen) => { el.innerHTML = engines.map((e) => `<option${e === chosen ? " selected" : ""}>${e}</option>`).join(""); };
    pick($("#from"), "PostgreSQL"); pick($("#to"), "MySQL");
    $("#cols").innerHTML = columns.map((c, i) => `<li data-i="${i}"><label><input type="checkbox" id="col-${c[0]}"${on[i] ? " checked" : ""}><span class="name">${c[0]}</span><span class="val">${c[1]}</span></label></li>`).join("");

    const wires = () => {
      const box = $("#loom").getBoundingClientRect();
      const at = (el) => { const r = el.getBoundingClientRect(); return [r.left - box.left, r.right - box.left, r.top - box.top + r.height / 2]; };
      const seam = box.width / 2;
      let s = `<defs><linearGradient id="w" gradientUnits="userSpaceOnUse" x1="${seam - 1}" x2="${seam + 1}" y1="0" y2="0"><stop offset="0" stop-color="#1c2250"/><stop offset="1" stop-color="#fff"/></linearGradient></defs>`;
      columns.forEach((c, i) => {
        const to = $(`#out [data-i="${i}"]`);
        if (!to) return;
        const [, x1, y1] = at($(`#cols [data-i="${i}"]`)), [left, , y2] = at(to);
        const a = x1 + 9, b = left - 9, bend = (b - a) * .55;
        // a hair of slope keeps the gradient from vanishing on flat lines
        s += `<path pathLength="1" class="${drawn ? "" : "draw"}" stroke="url(#w)" d="M${a} ${y1}C${a + bend} ${y1} ${b - bend} ${y2 + .01} ${b} ${y2 + .01}"/><circle cx="${a}" cy="${y1}" r="6" fill="#1c2250"/><circle cx="${b}" cy="${y2}" r="6" fill="#fff"/>`;
      });
      $("#wires").innerHTML = s;
    };
    let drawn = false;
    const show = () => {
      all("#cols li").forEach((li, i) => li.classList.toggle("off", !on[i]));
      const rows = columns.map((c, i) => [c, i]).filter(([, i]) => on[i]).sort((a, b) => a[0][4] - b[0][4]);
      if (mode === "table") {
        $("#outName").textContent = "dim_customer";
        $("#out").innerHTML = rows.map(([c, i]) => `<div class="row" data-i="${i}"><span class="name">${c[2]}</span><span class="val">${c[3]}</span></div>`).join("") || "<p>Tick a column to copy it.</p>";
      } else {
        $("#outName").textContent = "GET /api/customers/7";
        $("#out").innerHTML = `<pre><code>{\n  "status": "success",\n  "data": {\n${rows.map(([c, i], n) => `    <span data-i="${i}">"${c[2]}": ${c[5]}</span>${n < rows.length - 1 ? "," : ""}`).join("\n")}\n  }\n}</code></pre>`;
      }
      $("#toLine").style.visibility = mode === "api" ? "hidden" : "";
      wires();
    };
    $("#cols").onchange = (e) => { on[e.target.closest("li").dataset.i] = e.target.checked; show(); };
    all("[data-mode]").forEach((b) => { b.onclick = () => { mode = b.dataset.mode; all("[data-mode]").forEach((x) => x.setAttribute("aria-pressed", x === b)); show(); }; });
    show();
    setTimeout(() => { drawn = true; }, 1000);
    new ResizeObserver(wires).observe($("#loom"));
    document.fonts?.ready.then(wires);
  }

  const form = $("#contact"), sent = $("#sent");
  if (form) {
    form.onsubmit = async (e) => {
      e.preventDefault();
      const button = form.querySelector("button");
      button.disabled = true; sent.textContent = "Sending...";
      const byMail = `Or write to ${form.dataset.email}.`;
      try {
        const res = await fetch(form.action, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.fromEntries(new FormData(form))) });
        const body = await res.json().catch(() => ({}));
        if (res.ok && body.ok) { form.reset(); sent.textContent = "Your message was sent. We will answer by email."; }
        else sent.textContent = `Your message was not sent. ${typeof body.detail === "string" ? body.detail : "Check what you entered and try again."} ${byMail}`;
      } catch { sent.textContent = `Your message was not sent, because our server did not answer. Your text is still here. Try again, or write to ${form.dataset.email}.`; }
      button.disabled = false;
    };
  }

  const find = $("#find"), names = all(".where li");
  if (find) {
    find.oninput = () => {
      const q = find.value.trim().toLowerCase();
      let n = 0;
      names.forEach((li) => { const hit = li.textContent.toLowerCase().includes(q) || li.closest(".where").firstChild.textContent.toLowerCase().includes(q); li.classList.toggle("dim", !hit); n += hit; });
      $("#found").textContent = !q ? "" : n ? `${n} found` : "Not in the list. Write to us and tell us which one you use.";
    };
  }

  // The example findings on the security page. Without JavaScript, all of them show.
  const picks = all("[data-find]");
  const choose = (id) => { picks.forEach((b) => b.setAttribute("aria-pressed", b.dataset.find === id)); all(".fix").forEach((f) => { f.hidden = f.id !== id; }); };
  picks.forEach((b) => { b.onclick = () => {
    choose(b.dataset.find);
    const fix = $(`#${b.dataset.find}`);  // on a phone the steps are below the list
    if (fix.getBoundingClientRect().top > b.getBoundingClientRect().bottom) fix.scrollIntoView();
  }; });
  if (picks.length) choose(picks[0].dataset.find);

  const topic = $("#find-topic"), book = all("[data-words]");
  if (topic) topic.oninput = () => {
    const words = topic.value.trim().toLowerCase().split(/\s+/);
    let n = 0;
    book.forEach((li) => { li.hidden = !words.every((w) => li.dataset.words.includes(w)); n += !li.hidden; });
    $("#topics-found").textContent = !topic.value.trim() ? "" : n ? `${n} found` : "No topic found. Try another word, or write to us.";
  };
  if (matchMedia("(max-width: 820px)").matches) all(".topics").forEach((d) => { d.open = false; });

  if ($(".plans")) {
    let term = "month", cur = "inr";
    const prices = () => {
      all(".price b[data-inr-month]").forEach((b) => { b.textContent = b.getAttribute(`data-${cur}-${term}`); });
      all(".price .per").forEach((s) => { s.textContent = term === "month" ? "a month" : "a year"; });
      all("[data-term]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.term === term));
      all("[data-cur]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.cur === cur));
    };
    all("[data-term]").forEach((b) => { b.onclick = () => { term = b.dataset.term; prices(); }; });
    all("[data-cur]").forEach((b) => { b.onclick = () => { cur = b.dataset.cur; prices(); }; });
  }
}
