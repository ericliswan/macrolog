"use strict";
const $ = (s) => document.querySelector(s);
const state = { editing: null, open: new Set(), day: null, items: {}, date: null, today: null, days: "30", rev: null, settings: null, lastLoad: 0, charts: {} };
// chart colours come from the CSS tokens, so charts follow the light/dark theme
const C = {};
const TOKENS = { text2: "text-2", muted: "muted", line: "line", surface: "card", blue: "blue", good: "good", warn: "warn",
                 today: "today", band: "band", s2: "s2", s3: "s3", s4: "s4" };
function readTheme() {
  const css = getComputedStyle(document.documentElement);
  for (const [k, v] of Object.entries(TOKENS)) C[k] = css.getPropertyValue(`--${v}`).trim();
  Chart.defaults.color = C.text2;
  Chart.defaults.borderColor = C.line;
}

// ---- helpers
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const fmt = (n) => Math.round(n).toLocaleString();
const unit = () => state.settings?.energy_unit || "kcal";
const E = (kcal) => (unit() === "kJ" ? kcal * 4.184 : kcal);
const addDays = (d, n) => { const x = new Date(d + "T00:00:00Z"); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const dayFmt = (d, o) => new Date(d + "T00:00:00Z").toLocaleDateString(undefined, { timeZone: "UTC", ...o });
const weekday = (d) => dayFmt(d, { weekday: "short" });
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const withUnit = (n, u) => `${n}<small> ${u}</small>`;  // number with a quieter unit, Apple Health style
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
    const [day, range, settings, half] = await Promise.all([
      api(`/api/day${q}`), api(`/api/range?days=${state.days}`), api("/api/settings"), api("/api/range?days=182")]);
    const span = `?start=${range.start}&end=${range.end}`;
    const [weights, foods] = await Promise.all([api(`/api/weights${span}`), api(`/api/top-foods${span}`)]);
    state.settings = settings.settings;
    if (state.settings.setup_done === false && !state.welcomed) {  // first launch: ask for goal and targets once
      state.welcomed = true;
      $("#welcome").hidden = false;
      $("#open-settings").click();
    }
    state.today = range.end;
    state.lastLoad = Date.now();
    state.day = day;
    renderHeader(day);
    renderBudget(day.budget);
    renderMeals(day);
    renderStats(range);
    renderCharts(range.days);
    renderWeight(weights, range.days);
    renderMealTypes(range.by_meal_type);
    renderTopFoods(foods);
    renderHeatmap(half.days);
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
  $("#equation").innerHTML = `<span class="hero">${fmt(E(Math.abs(d.remaining)))}</span>
    <span class="hero-unit">${u} ${d.remaining >= 0 ? "left" : "over"}</span>
    <span class="sub">${fmt(E(d.target))} target − ${fmt(E(d.eaten))} eaten</span>`;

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
  $("#pace").classList.toggle("paced", !!b.pace);

  const meter = (label, m, u, k) => `<div class="meter ${k}"><span>${label}</span>
      <span class="val">${fmt(m.eaten)} / ${fmt(m.target)}${u} · ${left(m.remaining, u)}</span>
      <span class="bar"><i style="width:${Math.min(m.progress ?? m.eaten / m.target, 1) * 100}%"></i></span></div>`;
  const plain = (label, v, u, k) =>
    `<div class="meter plain ${k}"><span><i class="sw"></i>${label}</span><span class="val">${withUnit(fmt(v), u)}</span></div>`;
  const names = { protein_g: "Protein", carbs_g: "Carbs", fat_g: "Fat", fibre_g: "Fibre" };
  let html = Object.entries(names).map(([k, label]) => {
    const m = b.macros[k];
    if (m.target != null) return meter(label, m, " g", k);
    return k !== "fibre_g" ? plain(label, m.eaten, "g", k) : "";
  }).join("");
  const w = b.water;
  html += w.target ? meter("Water", { eaten: w.ml, target: w.target, remaining: w.remaining }, " ml", "water")
                   : plain("Water", w.ml, "ml", "water");
  $("#macros").innerHTML = html;

  const wk = b.weekly;
  let need = "Week closed";
  if (!wk.closed && wk.per_day_needed != null) {
    const span = b.date === wk.end ? weekday(wk.end) : `${weekday(b.date)}–${weekday(wk.end)}`;
    need = `${fmt(E(wk.per_day_needed))}/day needed ${span}`;
  }
  $("#weekly").innerHTML = `<p class="big">${fmt(E(Math.abs(wk.remaining)))}</p>
    <p class="hero-unit">${u} ${wk.remaining >= 0 ? "left" : "over"} this week</p>
    <p class="sub">${fmt(E(wk.target))} target − ${fmt(E(wk.eaten))} eaten</p><p class="note">${need}</p>`;
}

function renderMeals(day) {
  $("#excluded").checked = day.excluded;
  $("#add-form").elements.target.innerHTML = `<option value="new">New meal</option>` +
    day.meals.map((m) => `<option value="${m.id}">${esc(m.eaten_at.slice(11, 16))} ${esc(m.description)}</option>`).join("");
  document.querySelectorAll(".unit-label").forEach((el) => (el.textContent = unit()));
  if (state.editing) return;  // don't wipe an open edit form on a background refresh
  state.items = Object.fromEntries(day.meals.flatMap((m) => m.items).map((it) => [it.id, it]));
  const u = unit();
  const tags = (it) => [
    it.confidence === "low" ? `<span class="tag low" title="Low-confidence estimate">low confidence</span>` : "",
    it.source === "saved_food" ? `<span class="tag">saved</span>` : "",
    it.source === "label" ? `<span class="tag">label</span>` : "",
  ].join("");
  const del = (kind, id, what) => `<button class="del" data-kind="${kind}" data-id="${id}" title="Delete ${what}">${ICONS.del}<span class="vh">Delete ${what}</span></button>`;
  const pcf = (n) => `<span>P ${fmt(n.protein_g)}</span> · <span>C ${fmt(n.carbs_g)}</span> · <span>F ${fmt(n.fat_g)}</span>`;  // spans stop a wrap splitting "C" from its value
  const row = (it, pre = "") => `<li>
        <span class="item"><span class="name">${esc(it.name)}${tags(it)}</span>
          <span class="detail">${pre}${it.quantity ? `${esc(it.quantity)} · ` : ""}${pcf(it)}</span></span>
        <span class="kcal">${withUnit(fmt(E(it.calories)), u)}</span>
        <span class="acts"><button class="edit" data-id="${it.id}" title="Edit">${ICONS.edit}<span class="vh">Edit</span></button>${del("items", it.id, "item")}</span></li>`;
  const order = ["breakfast", "lunch", "dinner", "snack"];
  const html = order.map((type) => {
    const meals = day.meals.filter((m) => m.meal_type === type);
    return meals.map((m) => {
      const when = `${cap(type)} · ${esc(m.eaten_at.slice(11, 16))} · `;
      // a food logged on its own has nothing to expand, so it is a plain row (deleting it deletes the meal)
      if (m.items.length === 1) return `<div class="meal"><ul class="items single">${row(m.items[0], when)}</ul></div>`;
      const open = state.open.has(m.id), t = m.totals;
      return `<div class="meal">
      <div class="meal-head"><button class="title" data-meal="${m.id}" aria-expanded="${open}" aria-controls="meal-${m.id}">${ICONS.chev}
          <span class="item"><span class="name">${esc(cap(m.description))}${m.items.some((it) => it.confidence === "low") ? `<span class="tag low" title="Has a low-confidence estimate">low confidence</span>` : ""}</span>
          <span class="detail">${when}${pcf(t)}</span></span></button>
        <span class="kcal">${withUnit(fmt(E(t.calories)), u)}</span>
        <span class="acts">${del("meals", m.id, "meal")}</span></div>
      <ul class="items" id="meal-${m.id}"${open ? "" : " hidden"}>${m.items.map((it) => row(it)).join("")}</ul></div>`;
    }).join("");
  }).join("");
  $("#meals").innerHTML = html || `<p class="empty">${day.budget.is_today ? "Nothing logged yet. Tell Claude what you ate, or add it below." : "Nothing logged."}</p>`;
}

const ICONS = {
  chev: `<svg class="chev" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="m6 3 5 5-5 5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  edit: `<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="m10.5 3 2.5 2.5L6 12.5l-3.25.75L3.5 10z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>`,
  del: `<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M2.75 4.25h10.5M6.25 4.25V2.75h3.5v1.5M4.25 4.25l.6 9h6.3l.6-9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
};

// ---- stats cards (§7.4)
function renderStats(r) {
  const u = unit(), w = r.weight, m = r.maintenance, a = r.averages;
  const signed = (n, d) => `${n > 0 ? "+" : ""}${n.toFixed(d)}`, kg = (n, d = 1) => `${signed(n, d)} kg`;
  const card = (label, value, sub = "", extra = "") =>
    `<div class="stat"><div class="label">${label}</div><div class="value">${value}</div><p class="sub">${sub}</p>${extra}</div>`;
  const cards = [
    card("Avg calories", a ? withUnit(fmt(E(a.calories)), u) : "–", a ? "" : "no counted days"),
    card("Avg protein", a ? withUnit(fmt(a.protein_g), "g") : "–"),
    card("Hit rate", r.hit_rate != null ? `${Math.round(r.hit_rate * 100)}%` : "–",
         r.counted_days ? `${Math.round(r.hit_rate * r.counted_days)} of ${r.counted_days} days` : ""),
  ];
  if (w.trend_kg != null) {
    cards.push(card("Trend weight", withUnit(w.trend_kg.toFixed(1), "kg"),
                    w.weekly_change_kg != null ? `${kg(w.weekly_change_kg, 2)}/week (last 21 days)` : "need 2+ weigh-ins"));
    const proj = w.projected_goal_date ? `on track for ${dayFmt(w.projected_goal_date, { day: "numeric", month: "short", year: "numeric" })}`
                                       : "not reached at the current rate";
    cards.push(w.kg_to_goal != null
      ? card("To goal", withUnit(signed(w.kg_to_goal, 1), "kg"), (w.required_kg_per_week != null ? `needs ${kg(w.required_kg_per_week, 2)}/week · ` : "") + proj)
      : card("To goal", "–", "set a goal weight in Settings"));
  } else {
    cards.push(card("Trend weight", "–", "log a weigh-in in Settings"));
  }
  if (m) {
    const s = m.suggested_target;
    cards.push(card("Est. maintenance", withUnit(fmt(E(m.maintenance)), u), `from ${m.counted_days} days of logging`,
      s != null ? `<p class="sub">Suggested target ${fmt(E(s))} ${u}</p><button id="use-suggested" data-kcal="${Math.round(s)}">Set as target</button>` : ""));
  } else {
    cards.push(card("Est. maintenance", "–", `needs 14 logged days and 5 weigh-ins in the last 21 days (${w.weigh_ins_21d} so far)`));
  }
  $("#stats").innerHTML = cards.join("");
}

// ---- charts
readTheme();
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { readTheme(); load(); });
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
  renderSplit(rows, labels, shown);
}

function renderSplit(rows, labels, shown) {
  const u = unit();
  const part = (label, key, k, colour, top) => ({
    label, data: rows.map((r) => (shown(r) ? E(r[key] * k) : null)), backgroundColor: colour,
    borderColor: C.surface, borderWidth: { top: 2 }, borderSkipped: "start",
    borderRadius: top ? { topLeft: 4, topRight: 4 } : 0, barPercentage: 0.8, categoryPercentage: 1 });
  const opts = baseOptions({
    filter: (i) => i.raw != null,
    callbacks: { label: (i) => `${i.dataset.label} ${fmt(i.raw)} ${u}${rows[i.dataIndex].in_progress ? " so far" : ""}` },
  });
  opts.scales.x.stacked = opts.scales.y.stacked = true;
  upsertChart("split", "#split-chart", {
    type: "bar",
    data: { labels, datasets: [part("Protein", "protein_g", 4, C.blue), part("Carbs", "carbs_g", 4, C.s2),
                               part("Fat", "fat_g", 9, C.s3, true)] },
    options: opts,
  });
}

function renderWeight(w, rows) {
  const labels = rows.map((r) => dayFmt(r.date, { day: "numeric", month: "short" }));
  const at = (obj) => rows.map((r) => obj[r.date] ?? null);
  const opts = baseOptions({ filter: (i) => i.raw != null, callbacks: { label: (i) => `${i.dataset.label} ${i.raw.toFixed(1)} kg` } });
  opts.scales.y.beginAtZero = false;
  upsertChart("weight", "#weight-chart", {
    type: "line",
    data: { labels, datasets: [
      { label: "Weigh-in", data: at(w.weigh_ins), showLine: false, pointRadius: 3, pointBackgroundColor: C.muted, pointBorderWidth: 0 },
      { label: "Trend", data: at(w.trend), borderColor: C.blue, borderWidth: 2, pointRadius: 0, spanGaps: true },
      { label: "Goal", data: rows.map(() => w.goal_kg), borderColor: C.text2, borderDash: [5, 4], borderWidth: 2, pointRadius: 0 },
      { label: "Required pace", data: at(w.pace), borderColor: C.s2, borderDash: [5, 4], borderWidth: 2, pointRadius: 0 },
    ] },
    options: opts,
  });
}

function renderMealTypes(by) {
  const MEAL_COLOURS = { breakfast: C.blue, lunch: C.s2, dinner: C.s3, snack: C.s4 };
  const u = unit(), types = Object.keys(MEAL_COLOURS).filter((t) => by[t]);
  const total = types.reduce((n, t) => n + by[t], 0);
  upsertChart("meals", "#meal-chart", {
    type: "doughnut",
    data: { labels: types.map(cap), datasets: [{ data: types.map((t) => E(by[t])), backgroundColor: types.map((t) => MEAL_COLOURS[t]),
                                        borderColor: C.surface, borderWidth: 2 }] },
    options: { maintainAspectRatio: false, animation: false, cutout: "62%", plugins: { legend: { display: false },
      tooltip: { callbacks: { label: (i) => `${fmt(i.raw)} ${u} · ${Math.round((100 * i.raw) / E(total))}%` } } } },
  });
  $("#meal-legend").innerHTML = types.length
    ? types.map((t) => `<li><i class="sw" style="background:${MEAL_COLOURS[t]}"></i>${cap(t)} ${Math.round((100 * by[t]) / total)}%</li>`).join("")
    : `<li>Nothing logged</li>`;
}

function renderTopFoods(foods) {
  $("#top-foods tbody").innerHTML = foods.map((f) => `<tr><td>${esc(f.name)}${f.saved ? `<span class="tag">saved</span>` : ""}</td>
    <td>${f.times}</td><td>${fmt(E(f.avg_calories))} ${unit()}</td></tr>`).join("")
    || `<tr><td colspan="3" class="muted">Nothing logged in this range</td></tr>`;
}

const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];
function renderHeatmap(rows) {
  const u = unit();
  const pad = (new Date(rows[0].date + "T00:00:00Z").getUTCDay() - WEEKDAYS.indexOf(state.settings.week_start) + 7) % 7;
  const cols = Math.ceil((pad + rows.length) / 7), col = (i) => Math.floor((pad + i) / 7);
  $("#months").innerHTML = rows.map((r, i) => (r.date.endsWith("-01") && col(i) < cols - 1
    ? `<span style="left:calc(${col(i)} * (100% + 3px) / ${cols})">${dayFmt(r.date, { month: "short" })}</span>` : "")).join("");
  $("#heatmap").innerHTML = "<span></span>".repeat(pad) + rows.map((r) => {
    let cls = "", text = "nothing logged";
    if (r.excluded) { cls = "hatch"; text = "excluded"; }
    else if (r.calories != null) {
      cls = r.in_progress ? "today" : r.hit ? "good" : "warn";
      text = `${fmt(E(r.calories))} ${u}, ${fmt(r.protein_g)} g protein · ${r.in_progress ? "so far" : `${r.status}, ${r.hit ? "hit" : "missed"}`}`;
    }
    const label = `${dayFmt(r.date, { weekday: "short", day: "numeric", month: "short" })}: ${text}`;
    return `<button class="cell ${cls}${r.in_progress ? " is-today" : ""}" data-date="${r.date}" title="${esc(label)}" aria-label="${esc(label)}"></button>`;
  }).join("");
}

// ---- interactions
function go(date) { state.editing = null; state.date = !date || date >= state.today ? null : date; load(); }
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

function armed(btn) {  // first click arms the button for 3 s, the second click goes through
  if (btn.classList.contains("armed")) return true;
  const was = btn.innerHTML;
  btn.classList.add("armed");
  btn.textContent = "Confirm";
  setTimeout(() => { btn.classList.remove("armed"); btn.innerHTML = was; }, 3000);
  return false;
}

const kcalIn = (v) => (unit() === "kJ" ? v / 4.184 : v);  // inputs are in the display unit, storage is kcal
const r1 = (n) => Math.round(n * 10) / 10;

function editItem(li, it) {
  state.editing = it.id;
  const num = (name, v, label) =>
    `<label>${label} <input name="${name}" type="number" min="0" step="any" value="${v}"></label>`;
  li.innerHTML = `<form class="item-edit" data-id="${it.id}">
    <input name="name" value="${esc(it.name)}" aria-label="Name" required>
    <input name="quantity" value="${esc(it.quantity)}" aria-label="Quantity" placeholder="quantity">
    ${num("calories", Math.round(E(it.calories)), unit())}${num("protein_g", r1(it.protein_g), "P")}
    ${num("carbs_g", r1(it.carbs_g), "C")}${num("fat_g", r1(it.fat_g), "F")}
    <button>Save</button><button type="button" class="cancel">Cancel</button></form>`;
  li.querySelector("input").focus();
}

$("#meals").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target, body = {};
  for (const el of f.elements) {  // send only what changed, so untouched values keep their precision
    if (!el.name || el.value === el.defaultValue) continue;
    body[el.name] = el.type === "number" ? Number(el.value) : el.value;
  }
  if ("calories" in body) body.calories = kcalIn(body.calories);
  try {
    if (Object.keys(body).length) await api(`/api/items/${f.dataset.id}`, "PATCH", body);
    state.editing = null;
    load();
  } catch (err) { showError(err); }
};

$("#meals").onclick = async (e) => {
  const tg = e.target.closest("[data-meal]");
  if (tg) {  // show or hide a meal's ingredients; the open set survives re-renders
    const id = Number(tg.dataset.meal), open = !state.open.delete(id);
    if (open) state.open.add(id);
    tg.setAttribute("aria-expanded", open);
    return void ($(`#meal-${id}`).hidden = !open);
  }
  const ed = e.target.closest(".edit");
  if (ed) return editItem(ed.closest("li"), state.items[ed.dataset.id]);
  if (e.target.closest(".cancel")) { state.editing = null; return renderMeals(state.day); }
  const btn = e.target.closest(".del");
  if (!btn || !armed(btn)) return;
  try { await api(`/api/${btn.dataset.kind}/${btn.dataset.id}`, "DELETE"); load(); } catch (err) { showError(err); }
};

$("#excluded").onchange = async (e) => {
  try { await api(`/api/days/${$("#date").value}`, "POST", { excluded: e.target.checked }); load(); }
  catch (err) { e.target.checked = !e.target.checked; showError(err); }
};

$("#stats").onclick = async (e) => {
  const btn = e.target.closest("#use-suggested");
  if (!btn || !armed(btn)) return;
  try { await api("/api/targets", "POST", { calories: Number(btn.dataset.kcal), note: "suggested from maintenance estimate" }); load(); }
  catch (err) { showError(err); }
};

$("#heatmap").onclick = (e) => {
  const cell = e.target.closest(".cell");
  if (cell) { go(cell.dataset.date); window.scrollTo({ top: 0, behavior: "smooth" }); }
};

// ---- settings dialog
const formBody = (form) => {
  const out = {};
  for (const el of form.elements) {
    if (!el.name || el.value === "" || el.disabled) continue;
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

$("#settings").addEventListener("close", () => {
  if ($("#welcome").hidden) return;
  $("#welcome").hidden = true;
  api("/api/settings", "PUT", { setup_done: true }).catch(showError);
});

$("#open-settings").onclick = async () => {
  try {
    const s = await api("/api/settings");
    document.querySelectorAll("dialog .msg").forEach((m) => (m.textContent = ""));
    fill($("#settings-form"), s.settings);
    const tf = $("#targets-form");
    tf.reset();
    fill(tf, { ...s.targets, calories: Math.round(E(s.targets.calories)), effective_from: state.today });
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

// ---- add food: quick-add a saved food, or enter an item by hand
const addForm = $("#add-form");
function addMode() {
  const saved = !!addForm.elements.saved_food.value;
  addForm.querySelectorAll(".manual").forEach((l) => { l.hidden = saved; l.querySelector("input").disabled = saved; });
  addForm.querySelectorAll(".saved").forEach((l) => { l.hidden = !saved; l.querySelector("input").disabled = !saved; });
  addForm.elements.meal_type.disabled = addForm.elements.target.value !== "new";
}
addForm.onchange = addMode;
addMode();
$("#add").ontoggle = async (e) => {
  if (!e.target.open) return;
  try {
    const { saved_foods } = await api("/api/saved-foods");
    const sel = addForm.elements.saved_food, was = sel.value;
    sel.innerHTML = `<option value="">Enter manually</option>` + saved_foods.map((f) =>
      `<option value="${esc(f.name)}">${esc(f.name)} (${esc(f.serving)}, ${fmt(E(f.calories))} ${unit()})</option>`).join("");
    sel.value = was;
    addMode();
  } catch (err) { showError(err); }
};
submit(addForm, async (b) => {
  const item = b.saved_food ? { saved_food: b.saved_food, servings: b.servings ?? 1 }
    : { name: b.name, quantity: b.quantity, calories: kcalIn(b.calories), protein_g: b.protein_g,
        carbs_g: b.carbs_g, fat_g: b.fat_g, source: "manual" };
  const r = b.target !== "new"
    ? await api(`/api/meals/${b.target}/items`, "POST", { items: [item] })
    : await api("/api/meals", "POST", { items: [item], description: b.saved_food || b.name,
                                        meal_type: b.meal_type, date: state.date ?? undefined });
  if (r.warnings) return r.warnings.join(" ");
  addForm.querySelectorAll(".manual input").forEach((el) => (el.value = ""));
  return `Added ${b.saved_food || b.name} to ${r.meal.description}`;
});

// ---- polling: refetch when the data changes, and at least once a minute (pace moves with the clock)
async function poll() {
  try {
    const { rev } = await api("/api/rev");
    if (rev !== state.rev || Date.now() - state.lastLoad > 60000) { state.rev = rev; await load(); }
  } catch (e) { showError(e); }
}
poll();
setInterval(poll, 5000);
