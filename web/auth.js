"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const page = document.body.dataset.page;

  // ---------- helpers
  const b64e = (buf) => { let s = ""; for (const b of new Uint8Array(buf)) s += String.fromCharCode(b); return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); };
  const b64d = (str) => { const s = str.replace(/-/g, "+").replace(/_/g, "/"); const bin = atob(s + "=".repeat((4 - s.length % 4) % 4)); return Uint8Array.from(bin, (c) => c.charCodeAt(0)).buffer; };
  async function api(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}), credentials: "same-origin" });
    let j = {};
    try { j = await r.json(); } catch {}
    if (!r.ok) throw new Error(j.error || `Request failed (${r.status})`);
    return j;
  }
  const status = () => fetch("/auth/status", { credentials: "same-origin", cache: "no-store" }).then((r) => r.json());
  function say(text, kind) {
    const m = $("msg");
    if (!m) return;
    m.textContent = text || "";
    m.className = "msg" + (kind ? " " + kind : "");
    m.hidden = !text;
  }
  const guard = (fn) => async (e) => {
    if (e && e.preventDefault) e.preventDefault();
    say("");
    try { await fn(e); } catch (err) { say(err.name === "NotAllowedError" ? "Passkey request was cancelled or timed out." : err.message); }
  };
  const supportsPasskeys = () => !!(window.PublicKeyCredential && navigator.credentials);

  // ---------- passkeys (WebAuthn)
  async function passkeyCreate(name) {
    const { challenge_id, options } = await api("/auth/passkey/register/options");
    const pk = {
      ...options, challenge: b64d(options.challenge), user: { ...options.user, id: b64d(options.user.id) },
      excludeCredentials: (options.excludeCredentials || []).map((c) => ({ ...c, id: b64d(c.id) })),
    };
    const cred = await navigator.credentials.create({ publicKey: pk });
    const r = cred.response;
    const credential = {
      id: cred.id, rawId: b64e(cred.rawId), type: cred.type, clientExtensionResults: cred.getClientExtensionResults(),
      response: { clientDataJSON: b64e(r.clientDataJSON), attestationObject: b64e(r.attestationObject), transports: r.getTransports ? r.getTransports() : [] },
    };
    if (cred.authenticatorAttachment) credential.authenticatorAttachment = cred.authenticatorAttachment;
    await api("/auth/passkey/register/verify", { challenge_id, name, credential });
  }
  async function passkeyLogin() {
    const { challenge_id, options } = await api("/auth/passkey/options");
    const pk = { ...options, challenge: b64d(options.challenge), allowCredentials: (options.allowCredentials || []).map((c) => ({ ...c, id: b64d(c.id) })) };
    const cred = await navigator.credentials.get({ publicKey: pk });
    const r = cred.response;
    const credential = {
      id: cred.id, rawId: b64e(cred.rawId), type: cred.type, clientExtensionResults: cred.getClientExtensionResults(),
      response: { clientDataJSON: b64e(r.clientDataJSON), authenticatorData: b64e(r.authenticatorData), signature: b64e(r.signature) },
    };
    if (r.userHandle) credential.response.userHandle = b64e(r.userHandle);
    if (cred.authenticatorAttachment) credential.authenticatorAttachment = cred.authenticatorAttachment;
    await api("/auth/passkey/verify", { challenge_id, credential });
    location.href = "/";
  }

  // ---------- login page
  async function initLogin() {
    const st = await status();
    if (st.setup_required) { location.href = "/setup"; return; }
    if (st.state === "full") { location.href = "/"; return; }
    if (st.state === "enroll") { location.href = "/account"; return; }
    const pkOk = st.passkeys_supported && supportsPasskeys();
    $("pk-only").hidden = !pkOk;
    if (!pkOk && st.passkeys_note) { $("pk-note").textContent = st.passkeys_note; $("pk-note").hidden = false; }
    const showMfa = (methods) => {
      $("step-pw").hidden = true; $("step-mfa").hidden = false;
      const hasTotp = methods.includes("totp"), hasPk = methods.includes("passkey") && pkOk;
      $("totp").hidden = !hasTotp;
      $("pk-mfa").hidden = !hasPk;
      if (hasTotp) $("totp").elements.code.focus();
      if (!hasTotp && !hasPk) say("This account needs a passkey, but passkeys are not available on this address. Use the HTTPS address of wardwire.");
    };
    if (st.state === "pending") showMfa(["totp", "passkey"]);
    $("pw").addEventListener("submit", guard(async () => {
      const f = $("pw").elements;
      const r = await api("/auth/login", { username: f.username.value, password: f.password.value });
      f.password.value = "";
      if (r.state === "full") location.href = "/";
      else if (r.state === "enroll") location.href = "/account";
      else showMfa(r.methods || []);
    }));
    $("totp").addEventListener("submit", guard(async () => {
      await api("/auth/login/totp", { code: $("totp").elements.code.value });
      location.href = "/";
    }));
    $("pk-login").addEventListener("click", guard(passkeyLogin));
    $("pk-mfa").addEventListener("click", guard(passkeyLogin));
  }

  // ---------- setup page
  function initSetup() {
    status().then((st) => { if (!st.setup_required) location.href = "/login"; });
    $("setup").addEventListener("submit", guard(async () => {
      const f = $("setup").elements;
      if (f.password.value !== f.password2.value) throw new Error("The passwords do not match.");
      await api("/auth/setup", { username: f.username.value, password: f.password.value, code: f.code.value });
      location.href = "/login";
    }));
  }

  // ---------- account page
  async function initAccount() {
    let st = await status();
    if (!st.state || (st.state !== "full" && st.state !== "enroll")) { location.href = "/login"; return; }
    $("logout").addEventListener("click", async () => { await api("/auth/logout"); location.href = "/login"; });

    const render = async () => {
      st = await status();
      if (st.state === "full" && sessionStorage.getItem("ww-enrolling")) { sessionStorage.removeItem("ww-enrolling"); location.href = "/"; return; }
      $("who").textContent = st.username || "";
      const enroll = st.state === "enroll";
      if (enroll) sessionStorage.setItem("ww-enrolling", "1");
      $("enroll-banner").hidden = !enroll;
      $("back").hidden = enroll;
      $("sec-pw").hidden = enroll;
      // TOTP
      $("totp-state").textContent = st.totp ? "Turned on." : "Not set up.";
      $("totp-actions").innerHTML = "";
      if (!st.totp && $("totp-setup").hidden) {
        const b = document.createElement("button"); b.className = "btn"; b.type = "button"; b.textContent = "Set up authenticator app";
        b.addEventListener("click", guard(beginTotp)); $("totp-actions").append(b);
      }
      if (st.totp) {
        const b = document.createElement("button"); b.className = "btn ghost danger"; b.type = "button"; b.textContent = "Turn off";
        b.addEventListener("click", guard(async () => {
          const pw = prompt("Enter your password to turn off the authenticator app:");
          if (!pw) return;
          await api("/auth/totp/disable", { password: pw }); await render();
        })); $("totp-actions").append(b);
      }
      // passkeys
      const ok = st.passkeys_supported && supportsPasskeys();
      $("pk-add").hidden = !ok;
      $("pk-note").hidden = ok; $("pk-note").textContent = st.passkeys_note || "This browser does not support passkeys.";
      $("pk-list").innerHTML = "";
      for (const p of st.passkeys || []) {
        const li = document.createElement("li");
        const d = new Date((p.last_used || p.created) * 1000).toLocaleDateString("en-GB");
        const label = document.createElement("span"); label.textContent = p.name;
        const meta = document.createElement("span"); meta.className = "muted small"; meta.textContent = (p.last_used ? "last used " : "added ") + d;
        const del = document.createElement("button"); del.className = "btn ghost small danger"; del.type = "button"; del.textContent = "Remove";
        del.addEventListener("click", guard(async () => { if (!confirm(`Remove passkey "${p.name}"?`)) return; await api("/auth/passkey/delete", { id: p.id }); await render(); }));
        const left = document.createElement("span"); left.append(label, " ", meta);
        li.append(left, del); $("pk-list").append(li);
      }
      if (!(st.passkeys || []).length) { const li = document.createElement("li"); li.className = "muted small"; li.textContent = "No passkeys yet."; $("pk-list").append(li); }
    };

    async function beginTotp() {
      const r = await api("/auth/totp/begin");
      $("totp-secret").textContent = r.secret;
      try {
        const qr = qrcode(0, "M"); qr.addData(r.uri); qr.make();
        $("qr").innerHTML = qr.createSvgTag({ scalable: true, margin: 0 });
      } catch { $("qr").textContent = ""; }
      $("totp-setup").hidden = false; $("totp-actions").innerHTML = "";
      $("totp-confirm").elements.code.focus();
    }
    $("totp-confirm").addEventListener("submit", guard(async () => {
      await api("/auth/totp/confirm", { code: $("totp-confirm").elements.code.value });
      $("totp-setup").hidden = true; $("totp-confirm").reset(); say("Authenticator app turned on.", "ok");
      await render();
    }));
    $("pk-add").addEventListener("submit", guard(async () => {
      await passkeyCreate($("pk-add").elements.name.value);
      $("pk-add").reset(); say("Passkey added.", "ok"); await render();
    }));
    $("pw-change").addEventListener("submit", guard(async () => {
      const f = $("pw-change").elements;
      await api("/auth/password", { current: f.current.value, new: f.new.value });
      $("pw-change").reset(); say("Password changed. Other sessions were signed out.", "ok");
    }));
    await render();
  }

  if (page === "login") initLogin();
  else if (page === "setup") initSetup();
  else if (page === "account") initAccount();
})();
