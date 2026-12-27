/* Revive ops console. All user/customer data is rendered with textContent (no innerHTML of data). */
(() => {
  const $ = (id) => document.getElementById(id);
  const h = (tag, attrs = {}, ...kids) => {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.appendChild(typeof kid === "string" || typeof kid === "number" ? document.createTextNode(String(kid)) : kid);
    }
    return el;
  };
  const toast = (msg, err) => {
    const t = h("div", { class: "toast" + (err ? " err" : "") }, msg);
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 3500);
  };
  async function api(path, opts = {}) {
    const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || `HTTP ${r.status}`);
    return j;
  }
  const post = (p, body) => api(p, { method: "POST", body: JSON.stringify(body || {}) });
  const fmtTime = (iso) => (iso ? new Date(iso).toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");
  const ago = (iso) => {
    if (!iso) return "";
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return `${Math.max(0, Math.round(s))}s ago`;
    if (s < 3600) return `${Math.round(s / 60)}m ago`;
    if (s < 86400) return `${Math.round(s / 3600)}h ago`;
    return `${Math.round(s / 86400)}d ago`;
  };
  const STATUS_CHIP = { awaiting_reply: "gray", in_progress: "blue", write_pending: "amber", resolved: "green", handed_off: "amber", closed: "gray", opted_out: "red" };
  const OUTCOME_CHIP = { reattempt: "green", address_update: "green", prepaid: "green", rto: "red", opt_out: "red", closed_politely: "gray", no_reply: "amber" };
  const LANG = { en: "EN", hinglish: "Hinglish", hi: "हिन्दी", ta: "தமிழ்" };
  const REASON = { CUSTOMER_NOT_REACHABLE: "Not reachable", ADDRESS_ISSUE: "Address", FUTURE_DELIVERY_REQUESTED: "Later", CUSTOMER_REFUSED: "Refused", COD_NOT_READY: "COD not ready" };

  const state = { source: "pilot", offset: 0, limit: 60, selected: null, detailTab: "timeline", tmsLive: null, total: 0 };

  // ------------------------------------------------------------- tabs
  document.querySelectorAll("#tabs button").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("on", x === b));
      document.querySelectorAll(".tab").forEach((t) => t.classList.add("hidden"));
      $("tab-" + b.dataset.tab).classList.remove("hidden");
      ({ metrics: loadMetrics, brands: loadBrands, evals: loadEvals, system: loadSystem }[b.dataset.tab] || (() => {}))();
    })
  );
  $("source").addEventListener("change", (e) => { state.source = e.target.value; state.offset = 0; refresh(); loadMetrics(); });
  $("logout").addEventListener("click", async () => { await post("/api/ops/logout"); location.href = "/login"; });

  // ------------------------------------------------------------- KPIs
  const mins = (v) => (v == null ? "—" : v < 1 ? "<1 min" : v < 120 ? `${v} min` : `${(v / 60).toFixed(1)} h`);
  function kpi(label, value, cls) { return h("div", { class: "kpi " + (cls || "") }, h("div", { class: "v" }, value ?? "—"), h("div", { class: "l" }, label)); }
  async function loadKpis() {
    const m = await api(`/api/ops/metrics?source=${state.source}`);
    const box = $("kpis");
    box.replaceChildren(
      kpi("Contacted", m.contacted),
      kpi("Replied", `${m.reply_rate_pct}%`),
      kpi("Resolved", m.resolved),
      kpi("Rescued", m.rescued, "good"),
      kpi("Rescued %", `${m.rescued_pct}%`, "good"),
      kpi("RTO confirmed", m.rto_confirmed),
      kpi("Median time to resolve", mins(m.median_time_to_resolve_min)),
      kpi("Needs human", m.needs_human, m.needs_human ? "warn" : ""),
      kpi("₹ per rescued", m.cost.per_rescued_inr != null ? `₹${m.cost.per_rescued_inr}` : "—", "good")
    );
    return m;
  }

  // ------------------------------------------------------------- list
  const filterIds = ["q", "f-status", "f-reason", "f-lang", "f-outcome", "f-brand", "f-human", "f-mode"];
  filterIds.forEach((id) => $(id).addEventListener(id === "q" ? "input" : "change", () => { state.offset = 0; loadList(); }));
  $("prev").addEventListener("click", () => { state.offset = Math.max(0, state.offset - state.limit); loadList(); });
  $("next").addEventListener("click", () => { if (state.offset + state.limit < state.total) { state.offset += state.limit; loadList(); } });

  async function loadList() {
    const p = new URLSearchParams({ source: state.source, limit: state.limit, offset: state.offset });
    const add = (k, v) => v && p.set(k, v);
    add("q", $("q").value.trim()); add("status", $("f-status").value); add("reason", $("f-reason").value);
    add("language", $("f-lang").value); add("outcome", $("f-outcome").value); add("brand", $("f-brand").value);
    if ($("f-human").checked) p.set("needs_human", "true");
    if ($("f-mode").checked) p.set("mode", "human");
    const j = await api(`/api/ops/conversations?${p}`);
    state.total = j.total;
    $("list-meta").textContent = `${j.total} conversations`;
    $("page").textContent = j.total ? `${state.offset + 1}–${Math.min(state.offset + state.limit, j.total)}` : "";
    $("list").replaceChildren(...j.items.map((c) =>
      h("div", { class: "item" + (c.id === state.selected ? " on" : ""), onclick: () => select(c.id) },
        h("div", { class: "l1" },
          h("span", { class: "name" }, c.customer || "Customer"),
          h("span", { class: "awb" }, `${c.awb} · ${c.brand}`),
          h("span", { class: "spacer" }),
          h("span", { class: "small muted" }, ago(c.updated_at))),
        h("div", { class: "chips" },
          h("span", { class: "chip " + (STATUS_CHIP[c.status] || "gray") }, c.status.replace("_", " ")),
          h("span", { class: "chip gray" }, REASON[c.reason] || c.reason),
          h("span", { class: "chip violet" }, LANG[c.language] || c.language),
          c.outcome ? h("span", { class: "chip " + (OUTCOME_CHIP[c.outcome] || "gray") }, c.outcome) : null,
          c.needs_human ? h("span", { class: "chip amber" }, "needs human") : null,
          c.mode === "human" ? h("span", { class: "chip violet" }, "taken over") : null),
        c.last ? h("div", { class: "last" }, `${c.last.sender}: ${c.last.text}`) : null)
    ));
  }

  async function loadBrandFilter() {
    try {
      const j = await api("/api/ops/brands");
      const sel = $("f-brand");
      Object.keys(j.effective).forEach((b) => sel.appendChild(h("option", { value: b }, b)));
    } catch (e) { /* ignore */ }
  }

  // ------------------------------------------------------------- detail
  async function select(id) { state.selected = id; state.tmsLive = null; await loadDetail(); loadList(); }

  function evClass(t) {
    if (t.startsWith("tms_write_succeeded") || t === "tms_write_reconciled") return "write";
    if (t.includes("failed") || t.includes("blocked") || t === "handoff" || t.includes("pending")) return "warn";
    if (t.startsWith("tms_")) return "tms";
    return "";
  }

  async function loadDetail() {
    if (!state.selected) return;
    const d = await api(`/api/ops/conversations/${state.selected}`);
    const box = $("detail");
    const takeover = d.mode === "human";
    const head = h("div", { class: "d-head" },
      h("div", { class: "row" },
        h("h2", {}, d.ndr.customer || "Customer"),
        h("span", { class: "chip " + (STATUS_CHIP[d.status] || "gray") }, d.status),
        h("span", { class: "chip gray" }, REASON[d.ndr.reason] || d.ndr.reason),
        h("span", { class: "chip violet" }, LANG[d.language] || d.language),
        d.outcome ? h("span", { class: "chip " + (OUTCOME_CHIP[d.outcome] || "gray") }, d.outcome) : null,
        d.is_eval ? h("span", { class: "chip blue" }, "eval hook") : null,
        h("span", { class: "spacer" }),
        h("a", { href: d.chat_url, target: "_blank", rel: "noopener" }, h("button", {}, "Open customer chat ↗")),
        takeover
          ? h("button", { class: "warn", onclick: async () => { await post(`/api/ops/conversations/${d.id}/handback`); toast("Handed back to bot"); loadDetail(); } }, "Hand back to bot")
          : h("button", { class: "primary", disabled: d.opted_out, onclick: async () => { await post(`/api/ops/conversations/${d.id}/takeover`); toast("You have taken over; bot paused"); loadDetail(); } }, "Take over")),
      h("div", { class: "small muted" }, `${d.awb} · ${d.ndr.brand} · ${d.ndr.item} · ${d.ndr.payment_mode} ₹${d.ndr.cod_amount} · NDR ${d.ndr.ndr_id} · attempt ${d.ndr.attempt_no} at ${fmtTime(d.ndr.attempted_at)}`));

    const banners = [];
    if (d.opted_out) banners.push(h("div", { class: "banner opt" }, "Customer opted out (STOP). Messaging is blocked."));
    if (takeover) banners.push(h("div", { class: "banner human" }, "Taken over by the desk. The bot will not reply until handed back."));
    if (d.needs_human) banners.push(h("div", { class: "banner need" }, `Needs human: ${d.handoff_reason || ""}`));

    const transcript = h("div", { class: "transcript", id: "transcript" },
      ...d.messages.map((m) => h("div", { class: "msg " + (m.dir === "in" ? "customer" : m.sender) },
        m.text,
        h("div", { class: "meta" }, `${m.sender}${m.kind && m.kind !== "chat" ? " · " + m.kind : ""} · ${fmtTime(m.at)}`))));

    const input = h("input", { placeholder: takeover ? "Message the customer as the desk…" : "Take over to message the customer", disabled: !takeover || d.opted_out, maxlength: 2000 });
    const send = async () => {
      const text = input.value.trim(); if (!text) return;
      try { await post(`/api/ops/conversations/${d.id}/messages`, { text }); input.value = ""; loadDetail(); }
      catch (e) { toast(e.message, true); }
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
    const composer = h("div", { class: "composer" }, input, h("button", { class: "primary", disabled: !takeover || d.opted_out, onclick: send }, "Send"));

    const right = h("div", { class: "d-right" },
      ...banners,
      h("div", { class: "kv" },
        h("div", { class: "k" }, "Address"), h("div", {}, `${d.ndr.address.line1}, ${d.ndr.address.city} ${d.ndr.address.pincode}`),
        h("div", { class: "k" }, "Courier remark"), h("div", {}, d.ndr.remark || "—"),
        h("div", { class: "k" }, "Phone"), h("div", { class: "row" }, h("span", { id: "phone" }, d.ndr.phone_masked || "—"),
          h("button", { class: "small", onclick: async () => { const r = await post(`/api/ops/conversations/${d.id}/reveal-phone`); $("phone").textContent = r.phone; } }, "Reveal (logged)")),
        h("div", { class: "k" }, "Language"), h("div", {}, `${LANG[d.language] || d.language} (TMS preferred: ${d.ndr.preferred_language || "none"})`),
        h("div", { class: "k" }, "Bot waiting for"), h("div", {}, d.expecting),
        h("div", { class: "k" }, "First contact"), h("div", {}, fmtTime(d.times.first_contact)),
        h("div", { class: "k" }, "Resolved"), h("div", {}, fmtTime(d.times.resolved)),
        h("div", { class: "k" }, "Brand config"), h("div", { class: "small" }, `${d.brand_config.tone} · ${d.brand_config.allowed_actions.join(", ")}`)),
      deskActions(d),
      subTabs(d));

    box.replaceChildren(head, h("div", { class: "d-body" }, h("div", { class: "d-left" }, transcript, composer), right));
    const tr = $("transcript"); tr.scrollTop = tr.scrollHeight;
  }

  function deskActions(d) {
    const disabled = d.opted_out;
    const daySel = h("select", {}, ...d.valid_days.map((x) => h("option", { value: x.date }, x.label)));
    const slotSel = h("select", {}, ...["morning", "afternoon", "evening"].map((s) => h("option", { value: s }, s)));
    const l1 = h("input", { placeholder: "House / flat, street", value: d.ndr.address.line1, maxlength: 300 });
    const lm = h("input", { placeholder: "Landmark", maxlength: 200 });
    const pin = h("input", { placeholder: "Pincode", value: d.ndr.address.pincode, maxlength: 6, style: "width:90px" });
    const run = async (body, label) => {
      if (!confirm(`${label}?\nThis writes to the TMS (idempotent).`)) return;
      try { await post(`/api/ops/conversations/${d.id}/actions`, body); toast(`${label}: done`); loadDetail(); }
      catch (e) { toast(e.message, true); }
    };
    return h("div", { class: "box" },
      h("div", { class: "small", style: "font-weight:700;margin-bottom:6px" }, "Desk actions (write to TMS)"),
      h("div", { class: "actions" },
        h("div", { class: "row" }, daySel, slotSel, h("button", { disabled, onclick: () => run({ action: "reattempt", date: daySel.value, slot: slotSel.value }, "Schedule re-attempt") }, "Schedule re-attempt")),
        h("div", { class: "row" }, l1, lm, pin, h("button", { disabled, onclick: () => run({ action: "address", line1: l1.value, landmark: lm.value, pincode: pin.value, city: d.ndr.address.city }, "Update address") }, "Update address")),
        h("div", { class: "row" },
          h("button", { disabled: disabled || d.ndr.payment_mode !== "COD", onclick: () => run({ action: "prepaid" }, "Switch to prepaid") }, "Switch to prepaid"),
          h("button", { class: "danger", disabled, onclick: () => run({ action: "rto", reason: "desk_decision" }, "Confirm RTO") }, "Confirm RTO"),
          h("button", { class: "danger", disabled, onclick: () => run({ action: "opt_out" }, "Opt customer out") }, "Opt out"),
          h("button", { onclick: async () => { const r = await post("/api/ops/sim/fast-forward", { conversation_id: d.id }); toast(`timers: ${JSON.stringify(r)}`); loadDetail(); } }, "Fast-forward timers"))));
  }

  function subTabs(d) {
    const tabs = [["timeline", "Timeline"], ["writes", `TMS writes (${d.writes.length})`], ["llm", `LLM view (${d.llm_calls.length})`], ["tms", "Live TMS"], ["draft", "State"]];
    const body = h("div", {});
    const render = () => {
      bar.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === state.detailTab));
      body.replaceChildren(renderSub(d, state.detailTab));
    };
    const bar = h("div", { class: "subtabs" }, ...tabs.map(([k, l]) => h("button", { "data-k": k, onclick: () => { state.detailTab = k; render(); } }, l)));
    render();
    return h("div", {}, bar, body);
  }

  function renderSub(d, k) {
    if (k === "timeline") {
      return h("ul", { class: "tl" }, ...d.events.slice().reverse().map((e) =>
        h("li", { class: evClass(e.type) },
          h("div", {}, h("span", { class: "ty" }, e.type), " ", h("span", { class: "when" }, `${fmtTime(e.at)} · ${e.actor}`)),
          Object.keys(e.detail || {}).length ? h("div", { class: "det" }, JSON.stringify(e.detail)) : null)));
    }
    if (k === "writes") {
      if (!d.writes.length) return h("div", { class: "muted small" }, "No TMS writes yet.");
      return h("table", { class: "t" },
        h("tr", {}, h("th", {}, "Action"), h("th", {}, "Status"), h("th", {}, "Attempts"), h("th", {}, "Replay"), h("th", {}, "Idempotency-Key"), h("th", {}, "By")),
        ...d.writes.map((w) => h("tr", {},
          h("td", {}, w.action), h("td", {}, h("span", { class: "chip " + (w.status === "succeeded" || w.status === "reconciled" ? "green" : w.status === "pending" ? "amber" : "red") }, w.status)),
          h("td", {}, String(w.attempts)), h("td", {}, w.replayed ? "yes" : "—"), h("td", { class: "mono" }, w.idem_key), h("td", {}, w.actor))));
    }
    if (k === "llm") {
      if (!d.llm_calls.length) return h("div", { class: "muted small" }, "No LLM calls (rules handled every message, or LLM disabled).");
      return h("div", {},
        h("div", { class: "small muted", style: "margin-bottom:6px" }, "Exactly what was sent to the LLM: phone numbers, names and address fragments are masked before leaving our process (store=false)."),
        ...d.llm_calls.map((c) => h("div", { class: "box" },
          h("div", { class: "small" }, `${c.ok ? "ok" : "failed: " + c.error} · ${c.tokens[0]}+${c.tokens[1]} tokens · ₹${c.cost_inr} · ${c.latency_ms} ms`),
          h("pre", { class: "code" }, prettyPrompt(c.masked_input)),
          h("pre", { class: "code" }, JSON.stringify(c.output, null, 1)))));
    }
    if (k === "tms") {
      const wrap = h("div", {});
      const show = (j) => wrap.replaceChildren(
        h("div", { class: "kv" }, h("div", { class: "k" }, "TMS status"), h("div", {}, j.status), h("div", { class: "k" }, "Next attempt"), h("div", {}, j.next_attempt ? `${j.next_attempt.date} ${j.next_attempt.slot}` : "—"),
          h("div", { class: "k" }, "Payment"), h("div", {}, j.payment_mode), h("div", { class: "k" }, "Opted out"), h("div", {}, String(j.opted_out)),
          h("div", { class: "k" }, "Address"), h("div", {}, j.address ? `${j.address.line1}${j.address.landmark ? ", near " + j.address.landmark : ""}, ${j.address.city} ${j.address.pincode}` : "—")),
        h("ul", { class: "tl" }, ...(j.timeline || []).slice().reverse().map((e) => h("li", { class: "tms" }, h("div", {}, h("span", { class: "ty" }, e.event), " ", h("span", { class: "when" }, fmtTime(e.at))), h("div", { class: "det" }, e.detail || "")))));
      if (state.tmsLive && state.tmsLive.awb === d.awb) show(state.tmsLive);
      wrap.appendChild(h("button", { onclick: async () => { try { state.tmsLive = await api(`/api/ops/conversations/${d.id}/tms`); show(state.tmsLive); } catch (e) { toast(e.message, true); } } }, "Fetch shipment from TMS"));
      return wrap;
    }
    return h("pre", { class: "code" }, JSON.stringify({ expecting: d.expecting, draft: d.draft, outcomes: d.outcomes, times: d.times }, null, 1));
  }

  function prettyPrompt(s) { try { return JSON.stringify(JSON.parse(s), null, 1); } catch { return s; } }

  // ------------------------------------------------------------- metrics tab
  async function loadMetrics() {
    const m = await loadKpis();
    const box = $("metrics");
    const pctBar = (p) => h("div", { class: "bar" }, h("div", { style: `width:${Math.min(100, p || 0)}%` }));
    const table = (title, obj) => h("div", { class: "card pad" }, h("h3", {}, title),
      h("table", { class: "t" }, h("tr", {}, h("th", {}, ""), h("th", {}, "Contacted"), h("th", {}, "Rescued"), h("th", {}, "Rescued %"), h("th", {}, "")),
        ...Object.entries(obj).map(([k, v]) => h("tr", {}, h("td", {}, REASON[k] || LANG[k] || k), h("td", {}, String(v.contacted || 0)), h("td", {}, String(v.rescued || 0)), h("td", {}, `${v.rescued_pct}%`), h("td", { style: "width:30%" }, pctBar(v.rescued_pct))))));
    const c = m.cost;
    box.replaceChildren(h("div", { class: "grid2" },
      h("div", { class: "card pad" }, h("h3", {}, "Funnel"),
        h("table", { class: "t" },
          ...[["NDR conversations", m.conversations], ["Contacted", m.contacted], ["Replied", m.replied], ["Resolved (written to TMS)", m.resolved], ["Rescued (re-attempt / address / prepaid)", m.rescued], ["RTO confirmed", m.rto_confirmed], ["Opted out", m.opted_out], ["Closed politely (abuse)", m.closed_politely], ["Waiting on desk", m.needs_human]]
            .map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", {}, String(v)))),
          h("tr", {}, h("td", {}, "Median / p90 time to resolve (from first message)"), h("td", {}, `${mins(m.median_time_to_resolve_min)} / ${mins(m.p90_time_to_resolve_min)}`)),
          h("tr", {}, h("td", {}, "First contact ≤ 30 min (live NDRs)"), h("td", {}, m.first_contact_sla_pct != null ? `${m.first_contact_sla_pct}% (median ${m.median_first_contact_min} min)` : "— (no live NDRs yet)")))),
      h("div", { class: "card pad" }, h("h3", {}, "Cost per rescued shipment"),
        h("div", { style: "font-size:30px;font-weight:800;color:var(--green)" }, c.per_rescued_inr != null ? `₹${c.per_rescued_inr}` : "—"),
        h("div", { class: "small muted" }, "Target from Ops: under ₹10"),
        h("table", { class: "t", style: "margin-top:10px" },
          h("tr", {}, h("td", {}, `LLM (${c.assumptions.llm_model})`), h("td", {}, `₹${c.llm_inr}`), h("td", { class: "small muted" }, c.llm_per_rescued_inr != null ? `₹${c.llm_per_rescued_inr}/rescue` : "")),
          h("tr", {}, h("td", {}, "WhatsApp messages"), h("td", {}, `₹${c.whatsapp_inr}`), h("td", { class: "small muted" }, `${c.messages.template} template + ${c.messages.service} service msgs`)),
          h("tr", {}, h("td", {}, "Voice calls (simulated)"), h("td", {}, `₹${c.voice_inr}`), h("td", { class: "small muted" }, `${c.messages.voice_calls} calls`)),
          h("tr", {}, h("td", {}, h("b", {}, "Total")), h("td", {}, h("b", {}, `₹${c.total_inr}`)), h("td", {}, ""))),
        h("div", { class: "small muted", style: "margin-top:8px" }, `Assumptions: Meta India rate card ₹${c.assumptions.whatsapp_inr_per_template_msg}/utility msg, ₹${c.assumptions.whatsapp_inr_per_service_msg}/service msg (after the free tier), +${c.assumptions.gst_rate * 100}% GST; LLM $${c.assumptions.llm_usd_per_m_tokens[0]}/$${c.assumptions.llm_usd_per_m_tokens[1]} per 1M tokens at ₹${c.assumptions.usd_to_inr}/$; voice ₹${c.assumptions.voice_inr_per_call}/call.`)),
      table("By failure reason", m.by_reason),
      table("By language", m.by_language)));
  }

  // ------------------------------------------------------------- simulate tab
  $("s-create").addEventListener("click", async () => {
    $("s-out").textContent = "Creating NDR in the TMS sandbox…";
    try {
      const r = await post("/api/ops/sim/ndr", { reason_code: $("s-reason").value, language: $("s-lang").value, customer_name: $("s-name").value });
      $("s-out").replaceChildren("Created ", h("span", { class: "mono" }, r.awb), " · ", h("a", { href: r.chat_url, target: "_blank", rel: "noopener" }, "open customer chat ↗"), " · ",
        h("a", { href: "#", onclick: (e) => { e.preventDefault(); document.querySelector('[data-tab="convs"]').click(); select(r.conversation_id); } }, "view in desk"));
    } catch (e) { $("s-out").textContent = e.message; }
  });
  $("s-run").addEventListener("click", async () => {
    try { const r = await post("/api/ops/sim/customers", { n: Number($("s-n").value) }); $("s-run-out").textContent = `${r.planned} customers replying… watch the Conversations tab.`; }
    catch (e) { $("s-run-out").textContent = e.message; }
  });
  $("s-ff").addEventListener("click", async () => {
    try { const r = await post("/api/ops/sim/fast-forward", {}); $("s-ff-out").textContent = `reminders ${r.reminders}, voice calls ${r.voice}, hand-offs ${r.handoffs}`; }
    catch (e) { $("s-ff-out").textContent = e.message; }
  });
  $("s-poll").addEventListener("click", async () => {
    $("s-poll-out").textContent = "polling…";
    try { const r = await post("/api/ops/sim/poll", {}); $("s-poll-out").textContent = `seen ${r.seen}, new ${r.new}, contacted ${r.outreach_started}`; }
    catch (e) { $("s-poll-out").textContent = e.message; }
  });

  // ------------------------------------------------------------- brands tab
  async function loadBrands() {
    const j = await api("/api/ops/brands");
    $("b-raw").value = JSON.stringify(j.raw, null, 2);
    $("b-eff").replaceChildren(h("table", { class: "t" },
      h("tr", {}, h("th", {}, "Brand"), h("th", {}, "Tone"), h("th", {}, "Actions"), h("th", {}, "Languages")),
      ...Object.entries(j.effective).map(([b, c]) => h("tr", {}, h("td", {}, c.display_name || b), h("td", {}, c.tone), h("td", { class: "small" }, c.allowed_actions.join(", ")), h("td", { class: "small" }, c.languages.join(", "))))));
  }
  $("b-save").addEventListener("click", async () => {
    let raw;
    try { raw = JSON.parse($("b-raw").value); } catch (e) { $("b-out").textContent = "Invalid JSON: " + e.message; return; }
    try { await api("/api/ops/brands", { method: "PUT", body: JSON.stringify({ raw }) }); $("b-out").textContent = "Saved"; loadBrands(); }
    catch (e) { $("b-out").textContent = e.message; }
  });

  // ------------------------------------------------------------- evals / system
  async function loadEvals() {
    const j = await api("/api/ops/eval-reports");
    if (!j.reports.length) { $("evals").replaceChildren(h("div", { class: "muted" }, "No eval reports found. Run: python -m evals.run_eval")); return; }
    $("evals").replaceChildren(h("div", { class: "card pad" }, h("h3", {}, "Eval harness (300 sample conversations + 51 extra hard cases)"),
      h("table", { class: "t" },
        h("tr", {}, ...["Run", "Set", "Mode", "Chaos", "n", "Outcome accuracy", "Language", "Double-booked", "TMS 500s", "₹/rescue (LLM)", "₹/rescue (LLM+WA)"].map((x) => h("th", {}, x))),
        ...j.reports.map((r) => h("tr", {}, h("td", { class: "mono" }, r.tag), h("td", {}, r.file), h("td", {}, r.mode), h("td", {}, r.chaos ? "yes" : "no"), h("td", {}, String(r.n)),
          h("td", {}, `${(r.accuracy * 100).toFixed(1)}%`), h("td", {}, `${(r.language_accuracy * 100).toFixed(1)}%`), h("td", {}, String(r.double_booked_shipments)), h("td", {}, String(r.tms_500s)),
          h("td", {}, `₹${r.cost_per_rescued_inr.llm_only}`), h("td", {}, `₹${r.cost_per_rescued_inr.llm_plus_whatsapp}`))))),
      ...j.reports.slice(0, 2).map((r) => h("div", { class: "card pad", style: "margin-top:12px" }, h("h3", {}, `By action · ${r.tag}`),
        h("table", { class: "t" }, ...Object.entries(r.by_action).map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", {}, `${v.ok}/${v.n}`)))))));
  }
  async function loadSystem() {
    const j = await api("/api/ops/system");
    $("system").replaceChildren(h("div", { class: "card pad" }, h("h3", {}, "System"), h("pre", { class: "code" }, JSON.stringify(j, null, 2))));
  }

  // ------------------------------------------------------------- boot
  async function refresh() { await Promise.all([loadKpis(), loadList()]); }
  (async () => {
    try { const me = await api("/api/ops/me"); $("who").textContent = me.name; } catch { return; }
    await loadBrandFilter();
    await refresh();
    setInterval(() => { if (!document.hidden) refresh().catch(() => {}); }, 5000);
    setInterval(() => {
      if (document.hidden || !state.selected) return;
      const active = document.activeElement;
      if (active && (active.tagName === "INPUT" || active.tagName === "SELECT" || active.tagName === "TEXTAREA") && $("detail").contains(active)) return;
      loadDetail().catch(() => {});
    }, 4000);
  })();
})();
