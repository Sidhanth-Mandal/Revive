document.getElementById("f").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = document.getElementById("err");
  err.textContent = "";
  const r = await fetch("/api/ops/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: document.getElementById("name").value || "desk", password: document.getElementById("pw").value }),
  });
  if (r.ok) location.href = "/ops";
  else err.textContent = (await r.json().catch(() => ({}))).detail || "Login failed";
});
