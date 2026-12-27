(() => {
  const token = location.pathname.split("/").pop();
  const thread = document.getElementById("thread");
  const form = document.getElementById("form");
  const input = document.getElementById("text");
  const call = document.getElementById("call");
  const keypad = document.getElementById("keypad");
  const audio = document.getElementById("audio");
  let lastId = 0, busy = false, callShownFor = 0, callActive = false, lastVoiceMsg = 0, chatLang = "en";

  const linkify = (el, text) => {
    const parts = text.split(/(https?:\/\/[^\s]+)/g);
    parts.forEach((p) => {
      if (/^https?:\/\//.test(p)) { const a = document.createElement("a"); a.href = p; a.textContent = p; a.target = "_blank"; a.rel = "noopener noreferrer"; el.appendChild(a); }
      else el.appendChild(document.createTextNode(p));
    });
  };
  const time = (iso) => { try { return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch { return ""; } };

  function bubble(m) {
    const d = document.createElement("div");
    const mine = m.dir === "in";
    d.className = "b " + (mine ? "out" : "in") + (m.sender === "agent" ? " agent" : "") + (m.sender === "voice" ? " voice" : "");
    if (!mine && m.sender === "agent") { const w = document.createElement("div"); w.className = "who"; w.textContent = "Delivery desk"; d.appendChild(w); }
    if (m.sender === "voice") { const w = document.createElement("div"); w.className = "who"; w.textContent = m.kind === "voice_call" ? "📞 Voice call (simulated)" : "📞 IVR"; d.appendChild(w); }
    const body = document.createElement("div"); linkify(body, m.text); d.appendChild(body);
    const t = document.createElement("span"); t.className = "t"; t.textContent = time(m.at) + (mine ? " ✓✓" : ""); d.appendChild(t);
    thread.appendChild(d);
  }

  async function load() {
    const r = await fetch(`/api/chat/${token}?after=${lastId}`);
    if (!r.ok) { thread.textContent = "Chat not found."; return; }
    const j = await r.json();
    chatLang = j.language || "en";
    document.getElementById("title").textContent = `Dellivery · ${j.brand}`;
    document.getElementById("avatar").textContent = (j.brand || "D")[0].toUpperCase();
    document.getElementById("sub").textContent = `${j.first_name ? j.first_name + " · " : ""}${j.item || ""} · simulated WhatsApp`;
    let added = false;
    j.messages.forEach((m) => {
      bubble(m); lastId = Math.max(lastId, m.id); added = true;
      if (m.kind === "voice_call" && m.id > callShownFor) { callShownFor = m.id; lastVoiceMsg = m.id; showCall(m.text); }
    });
    if (added) thread.scrollTop = thread.scrollHeight;
    document.getElementById("closed").classList.toggle("hidden", !j.opted_out);
  }

  function showCall(script) {
    call.classList.remove("hidden");
    document.getElementById("callScript").textContent = script;
    document.getElementById("callState").textContent = "Incoming voice call (simulated IVR)";
    keypad.classList.add("hidden");
    document.getElementById("answer").classList.remove("hidden");
  }
  function speak(msgId, text, lang) {
    audio.src = `/api/chat/${token}/voice/audio/${msgId}`;
    audio.play().catch(() => {
      if ("speechSynthesis" in window) {
        const u = new SpeechSynthesisUtterance(text);
        u.lang = { ta: "ta-IN", hi: "hi-IN", hinglish: "hi-IN" }[lang] || "en-IN";
        speechSynthesis.speak(u);
      }
    });
  }
  document.getElementById("answer").addEventListener("click", () => {
    callActive = true;
    document.getElementById("answer").classList.add("hidden");
    document.getElementById("callState").textContent = "Connected · press a key";
    keypad.classList.remove("hidden");
    speak(lastVoiceMsg, document.getElementById("callScript").textContent, chatLang);
  });
  document.getElementById("decline").addEventListener("click", () => { call.classList.add("hidden"); audio.pause(); callActive = false; });
  ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"].forEach((k) => {
    const b = document.createElement("button"); b.type = "button"; b.textContent = k;
    b.addEventListener("click", async () => {
      if (!callActive) return;
      const r = await fetch(`/api/chat/${token}/voice/key`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ digit: k }) });
      const j = await r.json();
      if (j.prompt) document.getElementById("callScript").textContent = j.prompt;
      const before = lastId;
      await load();
      if (j.prompt) {
        const rr = await fetch(`/api/chat/${token}?after=${before}`);
        const fresh = await rr.json();
        const vp = fresh.messages.filter((m) => m.kind === "voice_prompt").pop();
        if (vp) speak(vp.id, vp.text, chatLang);
      }
      if (j.ended) {
        document.getElementById("callState").textContent = "Call ended";
        keypad.classList.add("hidden");
        setTimeout(() => call.classList.add("hidden"), 3500);
        callActive = false;
      }
    });
    keypad.appendChild(b);
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text || busy) return;
    busy = true; input.value = "";
    bubble({ dir: "in", sender: "customer", text, at: new Date().toISOString() });
    thread.scrollTop = thread.scrollHeight;
    try {
      await fetch(`/api/chat/${token}/messages`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
    } finally { busy = false; }
    // re-render authoritative thread
    thread.innerHTML = ""; lastId = 0; await load();
  });

  load();
  setInterval(() => { if (!busy) load(); }, 2500);
})();
