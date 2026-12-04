"use strict";
const $ = (s) => document.querySelector(s);
const state = { date: null, today: null, days: "30", rev: null, settings: null, lastLoad: 0, charts: {} };
const C = { text2: "#c3c2b7", muted: "#8f8e86", line: "#2e2e2b", surface: "#1a1a19", blue: "#3987e5",
            good: "#0ca30c", warn: "#fab219", today: "#6b6a64", band: "rgba(195,194,183,.15)" };

// ---- helpers
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const fmt = (n) => Math.round(n).toLocaleString();
const unit = () => state.settings?.energy_unit || "kcal";
const E = (kcal) => (unit() === "kJ" ? kcal * 4.184 : kcal);
const addDays = (d, n) => { const x = new Date(d + "T00:00:00Z"); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const dayFmt = (d, o) => new Date(d + "T00:00:00Z").toLocaleDateString(undefined, { timeZone: "UTC", ...o });
const weekday = (d) => dayFmt(d, { weekday: "short" });
const left = (n, u = "") => (n >= 0 ? `${fmt(n)}${u} left` : `${fmt(-n)}${u} over`);

async function api(path, method = "GET", body) {
  const opts = { method };
  if (method !== "GET") {
    opts.headers = { "Content-Type": "application/json" };  // the server rejects writes without it (CSRF guard)
    if (body !== undefined) opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  const text = await r.text();
  let data; try { data = JSON.parse(text); } catch { data = { error: text }; }
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

function showError(e) {
  const el = $("#error");
  el.hidden = !e;
  el.textContent = e ? `Couldn't load: ${e.message}` : "";
}

// ---- load + render
async function load() {
  try {
    const q = state.date ? `?date=${state.date}` : "";
    const [day, range, settings] = await Promise.all([
      api(`/api/day${q}`), api(`/api/range?days=${state.days}`), api("/api/settings")]);
    state.settings = settings.settings;
    state.today = range.end;
    state.lastLoad = Date.now();
    renderHeader(day);
    renderBudget(day.budget);
    renderMeals(day);
    renderCharts(range.days);
    showError(null);
  } catch (e) { showError(e); }
}

function renderHeader(day) {
  const b = day.budget, u = unit();
  $("#date").value = day.date;
  $("#date").max = state.today;
  $("#next").disabled = day.date >= state.today;
  $("#today").disabled = day.date === state.today;
  $("#streak").textContent = day.streak ? `${day.streak}-day streak` : "";
  const p = b.macros.protein_g;
  $("#strip").innerHTML = `<span>${left(E(b.daily.remaining), " " + u)}</span>` +
    (p.target != null ? `<span>${p.remaining >= 0 ? `${fmt(p.remaining)} g protein left` : `${fmt(-p.remaining)} g protein over`}</span>` : "");
  document.title = `${left(E(b.daily.remaining))} · Macrolog`;
}

function renderBudget(b) {
  const u = unit(), d = b.daily;
  $(".daily h2").textContent = b.is_today ? "Today" : dayFmt(b.date, { weekday: "long", day: "numeric", month: "short" });
  $("#equation").innerHTML = `Target ${fmt(E(d.target))} − Food ${fmt(E(d.eaten))} = <b>${left(E(d.remaining))}</b> <span class="muted">${u}</span>`;

  const circ = 2 * Math.PI * 50, ring = $("#ring-fg");
  ring.style.strokeDasharray = circ;
  ring.style.strokeDashoffset = circ * (1 - Math.min(d.progress, 1));
  $("#ring-pct").textContent = `${Math.round(d.progress * 100)}%`;
  $("#ring").setAttribute("aria-label", `${Math.round(d.progress * 100)}% of target eaten`);

  const tick = $("#pace-tick");
  tick.style.display = b.pace ? "" : "none";  // SVG ignores .hidden
  let pace;
  if (b.pace) {
    tick.setAttribute("transform", `rotate(${b.pace.fraction * 360} 60 60)`);
    const delta = Math.round(E(b.pace.delta) / 10) * 10;
    pace = Math.abs(delta) < 50 ? "On pace" : `~${fmt(Math.abs(delta))} ${delta < 0 ? "behind" : "ahead of"} pace`;
  } else if (!d.eaten) {
    pace = "Nothing logged";
  } else {
    pace = `Finished ${fmt(E(Math.abs(d.remaining)))} ${d.remaining >= 0 ? "under" : "over"} · ${d.status}${d.hit ? " (hit)" : ""}`;
  }
  $("#pace").textContent = pace;

  const meter = (label, m, u) => `<div class="meter"><span>${label}</span>
      <span class="val">${fmt(m.eaten)} / ${fmt(m.target)}${u} · ${left(m.remaining, u)}</span>
      <span class="bar"><i style="width:${Math.min(m.progress ?? m.eaten / m.target, 1) * 100}%"></i></span></div>`;
  const names = { protein_g: "Protein", carbs_g: "Carbs", fat_g: "Fat", fibre_g: "Fibre" };
  let html = Object.entries(names).map(([k, label]) => {
    const m = b.macros[k];
    if (m.target != null) return meter(label, m, " g");
    return k === "protein_g" ? `<div class="meter"><span>${label}</span><span class="val">${fmt(m.eaten)} g</span></div>` : "";
  }).join("");
  const w = b.water;
  html += w.target ? meter("Water", { eaten: w.ml, target: w.target, remaining: w.remaining }, " ml")
                   : `<div class="meter"><span>Water</span><span class="val">${fmt(w.ml)} ml</span></div>`;
  $("#macros").innerHTML = html;

  const wk = b.weekly;
  let need = "Week closed";
  if (!wk.closed && wk.per_day_needed != null) {
    const span = b.date === wk.end ? weekday(wk.end) : `${weekday(b.date)}–${weekday(wk.end)}`;
    need = `${fmt(E(wk.per_day_needed))}/day needed ${span}`;
  }
  $("#weekly").innerHTML = `<p class="big">${left(E(wk.remaining))}</p>
    <p class="muted">of ${fmt(E(wk.target))} ${u} · ${fmt(E(wk.eaten))} eaten so far</p><p>${need}</p>`;
}

function renderMeals(day) {
  $("#excluded").checked = day.excluded;
  const u = unit();
  const tags = (it) => [
    it.confidence === "low" ? `<span class="tag low" title="Low-confidence estimate">≈ low confidence</span>` : "",
    it.source === "saved_food" ? `<span class="tag">saved</span>` : "",
    it.source === "label" ? `<span class="tag">label</span>` : "",
  ].join("");
  const del = (kind, id) => `<button class="del" data-kind="${kind}" data-id="${id}">Delete</button>`;
  const order = ["breakfast", "lunch", "dinner", "snack"];
  const html = order.map((type) => {
    const meals = day.meals.filter((m) => m.meal_type === type);
    if (!meals.length) return "";
    return `<h3 class="type">${type}</h3>` + meals.map((m) => `<div class="meal">
      <div class="meal-head"><span class="muted">${esc(m.eaten_at.slice(11, 16))}</span>
        <span class="desc">${esc(m.description)}</span><span>${fmt(E(m.totals.calories))} ${u}</span>${del("meals", m.id)}</div>
      <ul class="items">${m.items.map((it) => `<li>
        <span>${esc(it.name)}${it.quantity ? ` <span class="muted">${esc(it.quantity)}</span>` : ""}${tags(it)}</span>
        <span>${fmt(E(it.calories))}</span>
        <span class="macros">P ${fmt(it.protein_g)} · C ${fmt(it.carbs_g)} · F ${fmt(it.fat_g)}</span>
        ${del("items", it.id)}</li>`).join("")}</ul></div>`).join("");
  }).join("");
  $("#meals").innerHTML = html || `<p class="muted">Nothing logged.</p>`;
}

// ---- charts
Chart.defaults.color = C.text2;
Chart.defaults.borderColor = C.line;
Chart.defaults.font.family = getComputedStyle(document.documentElement).fontFamily;

const baseOptions = (tooltip) => ({
  maintainAspectRatio: false, animation: false,
  interaction: { mode: "index", intersect: false },
  plugins: { legend: { display: false }, tooltip },
  scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 10, maxRotation: 0 } },
            y: { beginAtZero: true, grid: { color: C.line } } },
});

function upsertChart(key, canvas, config) {
  const ch = state.charts[key];
  if (!ch) { state.charts[key] = new Chart($(canvas), config); return; }
  ch.data = config.data;
  ch.options = config.options;
  ch.update("none");
}

function renderCharts(rows) {
  const u = unit(), tol = (state.settings?.tolerance_pct ?? 10) / 100;
  const labels = rows.map((r) => dayFmt(r.date, { day: "numeric", month: "short" }));
  const shown = (r) => r.calories != null && !r.excluded;  // empty and excluded days are gaps, not zeros
  const colour = (r) => (r.in_progress ? C.today : r.hit ? C.good : C.warn);
  const note = (r) => (r.excluded ? "Excluded" : r.calories == null ? "Nothing logged" : "");

  upsertChart("cal", "#cal-chart", {
    type: "bar",
    data: { labels, datasets: [
      { type: "line", data: rows.map((r) => E(r.target * (1 - tol))), stepped: "middle", borderWidth: 0, pointRadius: 0, order: 3 },
      { type: "line", data: rows.map((r) => E(r.target * (1 + tol))), stepped: "middle", borderWidth: 0, pointRadius: 0,
        fill: "-1", backgroundColor: C.band, order: 3 },
      { type: "line", label: "Target", data: rows.map((r) => E(r.target)), stepped: "middle", borderColor: C.text2,
        borderDash: [5, 4], borderWidth: 2, pointRadius: 0, order: 1 },
      { label: "Eaten", data: rows.map((r) => (shown(r) ? E(r.calories) : null)), backgroundColor: rows.map(colour),
        borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: "start", barPercentage: 0.8, categoryPercentage: 1, order: 2 },
    ] },
    options: baseOptions({
      filter: (i) => i.dataset.label && i.raw != null,
      callbacks: {
        label: (i) => {
          if (i.dataset.label === "Target") return `Target ${fmt(i.raw)} ${u}`;
          const r = rows[i.dataIndex];
          return `${fmt(i.raw)} ${u} · ${r.in_progress ? "so far" : `${r.status}, ${r.hit ? "hit" : "missed"}`}`;
        },
        footer: (items) => note(rows[items[0].dataIndex]),
      },
    }),
  });

  upsertChart("protein", "#protein-chart", {
    type: "line",
    data: { labels, datasets: [
      { label: "Protein", data: rows.map((r) => (shown(r) ? r.protein_g : null)), borderColor: C.blue, borderWidth: 2,
        pointRadius: 4, pointBackgroundColor: rows.map((r) => (r.in_progress ? C.today : C.blue)),
        pointBorderColor: C.surface, pointBorderWidth: 2, spanGaps: false,
        segment: { borderColor: (ctx) => (rows[ctx.p1DataIndex].in_progress ? C.today : undefined) } },  // today is partial
      { label: "Target", data: rows.map((r) => r.protein_target), stepped: "middle", borderColor: C.text2,
        borderDash: [5, 4], borderWidth: 2, pointRadius: 0 },
    ] },
    options: baseOptions({
      filter: (i) => i.raw != null,
      callbacks: { label: (i) => `${i.dataset.label} ${fmt(i.raw)} g${i.datasetIndex === 0 && rows[i.dataIndex].in_progress ? " so far" : ""}`, footer: (items) => note(rows[items[0].dataIndex]) },
    }),
  });
}

// ---- interactions
function go(date) { state.date = !date || date >= state.today ? null : date; load(); }
$("#prev").onclick = () => go(addDays($("#date").value, -1));
$("#next").onclick = () => go(addDays($("#date").value, 1));
$("#today").onclick = () => go(null);
$("#date").onchange = (e) => go(e.target.value);

document.querySelectorAll(".ranges button").forEach((btn) => {
  btn.setAttribute("aria-pressed", btn.dataset.days === state.days);
  btn.onclick = () => {
    state.days = btn.dataset.days;
    document.querySelectorAll(".ranges button").forEach((b) => b.setAttribute("aria-pressed", b === btn));
    load();
  };
});

$("#meals").onclick = async (e) => {
  const btn = e.target.closest(".del");
  if (!btn) return;
  if (!btn.classList.contains("armed")) {  // first click arms, second deletes
    btn.classList.add("armed");
    btn.textContent = "Confirm";
    setTimeout(() => { btn.classList.remove("armed"); btn.textContent = "Delete"; }, 3000);
    return;
  }
  try { await api(`/api/${btn.dataset.kind}/${btn.dataset.id}`, "DELETE"); load(); } catch (err) { showError(err); }
};

$("#excluded").onchange = async (e) => {
  try { await api(`/api/days/${$("#date").value}`, "POST", { excluded: e.target.checked }); load(); }
  catch (err) { e.target.checked = !e.target.checked; showError(err); }
};

// ---- settings dialog
const formBody = (form) => {
  const out = {};
  for (const el of form.elements) {
    if (!el.name || el.value === "") continue;
    out[el.name] = el.type === "number" ? Number(el.value) : el.value;
  }
  return out;
};
const fill = (form, obj) => { for (const el of form.elements) if (el.name in obj && obj[el.name] != null) el.value = obj[el.name]; };

function macroHint() {
  const f = $("#targets-form").elements, n = (k) => Number(f[k].value) || 0;
  const kcal = 4 * n("protein_g") + 4 * n("carbs_g") + 9 * n("fat_g");
  $("#macro-hint").textContent = kcal ? `Macros add up to ${fmt(E(kcal))} ${unit()} (4P + 4C + 9F)` : "";
}
$("#targets-form").oninput = macroHint;

$("#open-settings").onclick = async () => {
  try {
    const s = await api("/api/settings");
    document.querySelectorAll("dialog .msg").forEach((m) => (m.textContent = ""));
    fill($("#settings-form"), s.settings);
    const tf = $("#targets-form");
    tf.reset();
    fill(tf, { ...s.targets, calories: Math.round(E(s.targets.calories)), effective_from: state.today });
    document.querySelector(".unit-label").textContent = unit();
    $("#weight-form").elements.date.value = state.today;
    macroHint();
    $("#settings").showModal();
  } catch (err) { showError(err); }
};

function submit(form, send) {
  form.onsubmit = async (e) => {
    e.preventDefault();
    const msg = form.querySelector(".msg");
    try { msg.textContent = await send(formBody(form)); load(); } catch (err) { msg.textContent = err.message; }
  };
}
submit($("#weight-form"), async (body) => {
  const r = await api("/api/weights", "POST", body);
  return `Logged ${r.entry.kg} kg` + (r.trend_kg != null ? ` · trend ${r.trend_kg.toFixed(1)} kg` : "");
});
submit($("#targets-form"), async (body) => {
  if (unit() === "kJ") body.calories /= 4.184;  // stored in kcal
  await api("/api/targets", "POST", body);
  return `Saved, starting ${body.effective_from || "today"}`;
});
submit($("#settings-form"), async (body) => { await api("/api/settings", "PUT", body); return "Saved"; });

// ---- polling: refetch when the data changes, and at least once a minute (pace moves with the clock)
async function poll() {
  try {
    const { rev } = await api("/api/rev");
    if (rev !== state.rev || Date.now() - state.lastLoad > 60000) { state.rev = rev; await load(); }
  } catch (e) { showError(e); }
}
poll();
setInterval(poll, 5000);
