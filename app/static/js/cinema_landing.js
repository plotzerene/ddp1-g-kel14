// cinema_landing.js: pre-landing GET /.
// 1) Studio bioskop ilustrasi SVG 2.5D: 14 penonton berbaju adat yang kepala & matanya mengikuti kursor.
// 2) Alur Daftar -> Masuk -> /home di atas modal #auth-modal milik auth_modal.js (tanpa mengubah file itu).

const hero = document.getElementById("cinema-landing");
const stage = document.getElementById("cinema-stage");
const crowd = document.getElementById("cinema-crowd");

const CINEMA_THEME_COLOR = "#0B0F17";

function lockThemeColor() {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta && meta.getAttribute("content") !== CINEMA_THEME_COLOR) {
    meta.setAttribute("content", CINEMA_THEME_COLOR);
  }
}

lockThemeColor();
window.addEventListener("titiket:themechange", lockThemeColor);

initRegisterThenLogin();
if (hero && stage && crowd) initCrowd();

// Kembali lewat tombol Back (bfcache) setelah masuk: muat ulang agar server meneruskan ke /home.
window.addEventListener("pageshow", (event) => {
  if (event.persisted) window.location.reload();
  else lockThemeColor();
});

/* ------------------------------------------------------------------------
   Daftar -> Masuk
   /auth/register langsung membuat sesi login. Di halaman ini pengguna diminta
   masuk sekali dengan akun barunya, jadi sesi itu dilepas lalu tampilan login
   dibuka dengan email terisi. Listener capture di document berjalan lebih dulu
   daripada listener submit milik auth_modal.js pada #auth-modal.
   ------------------------------------------------------------------------ */
function initRegisterThenLogin() {
  const modal = document.getElementById("auth-modal");
  if (!modal) return;
  const feedback = document.getElementById("auth-feedback");
  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  let busy = false;

  const say = (text, isError) => {
    if (!feedback) return;
    feedback.textContent = text || "";
    feedback.classList.toggle("is-error", Boolean(isError));
    feedback.hidden = !text;
  };

  const postJson = async (url, payload) => {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload || {}),
    });
    let data = {};
    try { data = await res.json(); } catch (e) { data = {}; }
    if (data && data.csrf_token && window.TitiketCsrf && typeof window.TitiketCsrf.setToken === "function") {
      window.TitiketCsrf.setToken(data.csrf_token);
    }
    return { ok: res.ok, data };
  };

  document.addEventListener("submit", async (event) => {
    const form = event.target instanceof Element ? event.target.closest('[data-auth-form="register"]') : null;
    if (!form || !modal.contains(form)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (busy) return;

    const nameInput = form.querySelector('input[name="full_name"]');
    const emailInput = form.querySelector('input[name="email"]');
    const passInput = form.querySelector('input[name="password"]');
    const termsInput = form.querySelector('input[name="agree_terms"]');
    const email = emailInput ? emailInput.value.trim() : "";
    const password = passInput ? passInput.value.trim() : "";

    if (!email) { say("Mohon isi email terlebih dahulu.", true); emailInput && emailInput.focus(); return; }
    if (!EMAIL_RE.test(email)) { say("Format email belum valid.", true); emailInput.focus(); return; }
    if (password.length < 8) { say("Kata sandi minimal 8 karakter.", true); passInput && passInput.focus(); return; }
    if (termsInput && !termsInput.checked) { say("Setujui Syarat & Ketentuan terlebih dahulu.", true); termsInput.focus(); return; }

    busy = true;
    const submitBtn = form.querySelector('[type="submit"]');
    if (submitBtn) submitBtn.disabled = true;
    try {
      const reg = await postJson("/auth/register", {
        full_name: nameInput ? nameInput.value.trim() : "",
        email,
        password,
        agree_terms: true,
      });
      if (!reg.ok) {
        say(reg.data.message || reg.data.error || "Pendaftaran gagal. Coba lagi.", true);
        return;
      }
      await postJson("/auth/logout", {});
      form.reset();

      const notice = "Akun berhasil dibuat. Silakan masuk dengan akun barumu.";
      if (window.TitiketAuth && typeof window.TitiketAuth.openLogin === "function") {
        window.TitiketAuth.openLogin("login", notice);
      } else {
        const toLogin = modal.querySelector('[data-auth-view="register"] [data-auth-open="login"]');
        if (toLogin) toLogin.click();
        say(notice, false);
      }
      const loginEmail = document.getElementById("auth-login-email");
      const loginPass = document.getElementById("auth-login-pass");
      if (loginEmail) loginEmail.value = email;
      if (loginPass) { loginPass.value = ""; loginPass.focus(); }
    } catch (e) {
      say("Koneksi terputus. Coba lagi sebentar lagi.", true);
    } finally {
      busy = false;
      if (submitBtn) submitBtn.disabled = false;
    }
  }, true);
}

/* ------------------------------------------------------------------------
   Penonton 2.5D
   Tiap penonton punya lapisan back-layer, torso, head > face-features >
   eye-pupils, front-headgear. Kepala miring ±5°, wajah & pupil bergeser ke
   arah kursor, lapisan belakang bergeser berlawanan arah (parallax).
   ------------------------------------------------------------------------ */
function initCrowd() {
  const copy = hero.querySelector(".cinema-hero__copy");
  const light = hero.querySelector(".cinema-hero__light");
  const ambient = hero.querySelector(".cinema-hero__ambient");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  // Koordinat SVG: 14 penonton dalam lebar 1600 unit; dari y=118 (puncak kepala baris belakang) perlu ~470 unit sampai dada baris depan.
  const VB_CENTER = 800;
  const VB_TOP = 118;
  const VB_NEED = 470;
  const VB_FULL = 1600; // >= 1280px: 14 penonton penuh
  const TABLET_SCALE = 0.9; // 768-1279px: ukuran kepala tetap seperti desktop, ~7-9 penonton
  const MAX_RAKE = 110; // tambahan jarak antarbaris (unit) sebelum torso belakang kehabisan panjang
  const MAX_BOTTOM = 120; // torso baris depan paling jauh sampai sabuk
  const GAP = 28; // ruang napas di bawah "Masuk sebagai tamu"

  // <= 767px: 14 penonton yang sama disusun ulang jadi 4 baris rapat zig-zag 4-3-4-3 (belakang -> depan).
  // Jarak antarbaris tetap (tanpa rake): baris di depan menutup badan baris belakang mulai dada atas.
  const MOBILE_ROWS = [
    ["far", 0.74, ["dayak-m", "toraja-f", "betawi-m", "papua-m"]],
    ["back", 0.83, ["dayak-f", "maluku-m", "batak-f"]],
    ["mid", 0.92, ["batak-m", "toraja-m", "maluku-f", "bali-f"]],
    ["front", 1.01, ["bali-m", "papua-f", "betawi-f"]],
  ];
  const VB_MOBILE = 660; // lebar pandang: 3-4 penonton utuh per baris
  const M_TOP = 130; // puncak tutup kepala baris paling belakang
  const M_PITCH = 204; // jarak antarkursi per skala baris
  const M_SEAT = 0.8; // 256 x 0.8 = 205 >= pitch: sandaran bersentuhan, tanpa celah ke badan baris belakang
  const M_STEP = 120; // jarak antarbaris per skala baris: kepala sampai dada atas
  const M_FRONT = 245; // torso baris depan sampai sabuk
  const M_MAX = 0.48; // tinggi panggung maksimum terhadap layar
  const M_CROWN = 60; // ujung bulu mahkota tertinggi baris belakang (di atas M_TOP)
  const M_AIR_TOP = 24; // jarak minimum header -> wordmark
  const M_AIR_BOTTOM = 40; // jarak minimum "Masuk sebagai tamu" -> puncak mahkota
  const SVG_NS = "http://www.w3.org/2000/svg";
  const header = document.querySelector(".site-header");

  const rows = Array.from(crowd.querySelectorAll(".cinema-row"));
  let scale = 1;
  let stageTop = 0;
  let stageH = 0;
  let mobileRows = null;
  let mobileBottom = 0;
  let arranged = false;

  const people = Array.from(crowd.querySelectorAll(".aud")).map((el, i) => ({
    el,
    key: el.dataset.region + "-" + el.dataset.gender,
    home: el.getAttribute("transform"),
    x: Number(el.dataset.x),
    y: Number(el.dataset.y),
    row: rows.indexOf(el.closest(".cinema-row")),
    back: el.querySelector(".back-layer"),
    torso: el.querySelector(".torso"),
    head: el.querySelector(".head"),
    face: el.querySelector(".face-features"),
    eyes: el.querySelector(".eyes"),
    pupils: el.querySelector(".eye-pupils"),
    gear: el.querySelector(".front-headgear"),
    sx: 0,
    sy: 0,
    cx: 0,
    cy: 0,
    rate: 3.6 + ((i * 37) % 11) * 0.3,
    bias: (((i * 53) % 9) - 4) * 0.35,
    blinkAt: 1 + Math.random() * 4,
    blinkT: -1,
    doubled: false,
    lidOpen: true,
  }));

  const pointer = { x: 0, y: 0, mouse: false, touchUntil: 0 };
  const glow = { x: 0, y: 0, ax: 0, placed: false };
  let raf = 0;
  let last = 0;
  let clock = 0;

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const f = (n) => n.toFixed(2);

  // Skala dipilih dari lebar layar (bukan tinggi) agar kepala tidak pernah membengkak;
  // sisa tinggi diisi dengan rake antarbaris, lalu torso depan, lalu ruang napas di atas penonton.
  function layout() {
    const w = hero.clientWidth;
    const h = hero.clientHeight;
    const mobile = w < 768;
    const copyBottom = copy.offsetTop + copy.offsetHeight;
    arrange(mobile);
    if (mobile) {
      layoutMobile(w, h);
      return;
    }
    hero.style.removeProperty("--hero-top");
    hero.style.removeProperty("--hero-space");
    const view = w >= 1280 ? VB_FULL : Math.min(VB_FULL, w / TABLET_SCALE);
    stageH = Math.max(h - copyBottom - GAP, 160);
    scale = Math.min(w / view, stageH / VB_NEED);
    let spare = stageH / scale - VB_NEED;
    const rake = clamp(spare * 0.35, 0, MAX_RAKE);
    spare -= rake * 2;
    const bottom = clamp(spare, 0, MAX_BOTTOM);
    stageH -= Math.max(spare - bottom, 0) * scale;
    stageTop = Math.round(h - stageH);

    const vbX = VB_CENTER - w / scale / 2;
    stage.style.top = stageTop + "px";
    crowd.setAttribute("preserveAspectRatio", "xMidYMin meet");
    crowd.setAttribute("viewBox", `${f(vbX)} ${VB_TOP} ${f(w / scale)} ${f(stageH / scale)}`);
    rows.forEach((row, i) => (i ? row.setAttribute("transform", `translate(0 ${f(rake * i)})`) : null));
    people.forEach((p) => {
      p.sx = (p.x - vbX) * scale;
      p.sy = stageTop + (p.y + rake * p.row - VB_TOP) * scale;
    });
    if (!raf) placeLight(...lightTarget(performance.now()));
  }

  // Tinggi isi blok hero (wordmark -> "Masuk sebagai tamu"), tidak bergantung pada posisi/tinggi kotaknya.
  function heroContentHeight() {
    const boxes = Array.from(copy.children).map((el) => el.getBoundingClientRect()).filter((r) => r.height);
    return boxes.length ? Math.max(...boxes.map((r) => r.bottom)) - Math.min(...boxes.map((r) => r.top)) : 0;
  }

  // Panggung mobile menempel ke bawah layar dengan tinggi tetap dari isi 4 baris. Ruang antara bawah header
  // dan puncak mahkota tertinggi diberikan ke blok hero (CSS memusatkannya secara vertikal).
  function layoutMobile(w, h) {
    const need = mobileBottom - M_TOP;
    const headerBottom = header ? Math.max(header.getBoundingClientRect().bottom - hero.getBoundingClientRect().top, 0) : 0;
    const fit = (h - headerBottom - heroContentHeight() - M_AIR_TOP - M_AIR_BOTTOM) / (need + M_TOP - M_CROWN);
    scale = Math.max(Math.min(w / VB_MOBILE, (h * M_MAX) / need, fit), 160 / need);
    stageH = need * scale;
    stageTop = Math.round(h - stageH);
    const crownTop = stageTop - (M_TOP - M_CROWN) * scale;
    hero.style.setProperty("--hero-top", f(headerBottom) + "px");
    hero.style.setProperty("--hero-space", f(Math.max(crownTop - headerBottom, 0)) + "px");
    const vbX = VB_CENTER - w / scale / 2;
    stage.style.top = stageTop + "px";
    crowd.setAttribute("preserveAspectRatio", "xMidYMin meet");
    crowd.setAttribute("viewBox", `${f(vbX)} ${M_TOP} ${f(w / scale)} ${f(need)}`);
    people.forEach((p) => {
      p.sx = (p.x - vbX) * scale;
      p.sy = stageTop + (p.y - M_TOP) * scale;
    });
    if (!raf) placeLight(...lightTarget(performance.now()));
  }

  function svg(tag, attrs, parent) {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attrs).forEach(([name, value]) => node.setAttribute(name, value));
    parent.appendChild(node);
    return node;
  }

  // Dibangun sekali saat layar pertama kali <= 767px. Tiap baris: lajur sandaran tangan > kursi > penonton, semuanya solid.
  function buildMobileRows() {
    const byKey = new Map(people.map((p) => [p.key, p]));
    let y = 190;
    mobileRows = MOBILE_ROWS.map(([tier, k, who]) => {
      const g = svg("g", { class: `cinema-row cinema-row--${tier}`, display: "none" }, crowd);
      const pitch = M_PITCH * k;
      const shift = who.length % 2 ? 0 : pitch / 2;
      svg("rect", { class: "seat-riser", x: -3000, y: f(y + 112 * k), width: 7600, height: 3000 }, g);
      svg("rect", { class: "seat-arm", x: -3000, y: f(y + 112 * k), width: 7600, height: f(10 * k) }, g);
      for (let i = -7; i <= 7; i++) {
        svg("use", { href: "#seat", transform: `translate(${f(VB_CENTER + shift + i * pitch)} ${f(y + 44 * k)}) scale(${f(M_SEAT * k)} ${k})` }, g);
      }
      const members = who.map((key, i) => ({ p: byKey.get(key), x: VB_CENTER + (i - (who.length - 1) / 2) * pitch }));
      const row = { g, y, k, members };
      y += M_STEP * k;
      return row;
    });
    const front = mobileRows[mobileRows.length - 1];
    mobileBottom = front.y + M_FRONT * front.k;
  }

  // Pindahkan penonton antara susunan desktop (5-4-5, markup asli) dan mobile (4-3-4-3).
  function arrange(mobile) {
    if (mobile === arranged) return;
    arranged = mobile;
    if (mobile && !mobileRows) buildMobileRows();
    rows.forEach((row) => (mobile ? row.setAttribute("display", "none") : row.removeAttribute("display")));
    if (!mobileRows) return;
    mobileRows.forEach((row) => (mobile ? row.g.removeAttribute("display") : row.g.setAttribute("display", "none")));
    if (mobile) {
      mobileRows.forEach((row) => row.members.forEach(({ p, x }) => {
        row.g.appendChild(p.el);
        p.x = x;
        p.y = row.y;
        p.el.setAttribute("transform", `translate(${f(x)} ${f(row.y)}) scale(${row.k})`);
      }));
    } else {
      people.forEach((p) => {
        rows[p.row].appendChild(p.el);
        p.x = Number(p.el.dataset.x);
        p.y = Number(p.el.dataset.y);
        p.el.setAttribute("transform", p.home);
      });
    }
  }

  function pose(p, lid) {
    const dx = p.cx;
    const dy = p.cy;
    const rot = `rotate(${f(dx * 3.6 + p.bias)} 0 60)`;
    p.head.setAttribute("transform", rot);
    p.back.setAttribute("transform", `${rot} translate(${f(-dx * 3)} ${f(-dy * 2)})`);
    p.face.setAttribute("transform", `translate(${f(dx * 5)} ${f(dy * 3.5)})`);
    p.pupils.setAttribute("transform", `translate(${f(dx * 2.2)} ${f(dy * 1.8)})`);
    p.gear.setAttribute("transform", `translate(${f(dx * 2)} ${f(dy * 1.2)})`);
    p.torso.setAttribute("transform", `translate(${f(dx * 1.2)} 0)`);
    if (lid < 0.999) {
      p.eyes.setAttribute("transform", `translate(0 3) scale(1 ${lid.toFixed(3)}) translate(0 -3)`);
      p.lidOpen = false;
    } else if (!p.lidOpen) {
      p.eyes.removeAttribute("transform");
      p.lidOpen = true;
    }
  }

  function rest() {
    people.forEach((p) => {
      ["back", "torso", "head", "face", "pupils", "gear", "eyes"].forEach((key) => p[key].removeAttribute("transform"));
      p.cx = 0;
      p.cy = 0;
    });
  }

  function placeLight(x, y) {
    glow.x = x;
    glow.y = y;
    glow.placed = true;
    if (!light) return;
    light.style.setProperty("--mx", f(x) + "px");
    light.style.setProperty("--my", f(y) + "px");
  }

  // Titik sorot: kursor/jari bila ada, selain itu titik istirahat di tengah-atas penonton.
  function lightTarget(now) {
    if (pointer.mouse || now < pointer.touchUntil) return [pointer.x, pointer.y];
    return [hero.clientWidth / 2, stageTop + stageH * 0.3];
  }

  function target(now) {
    if (pointer.mouse || now < pointer.touchUntil) return [pointer.x, pointer.y];
    // Tanpa kursor: penonton menatap sekitar blok CTA sambil sesekali melirik.
    const w = hero.clientWidth;
    return [w / 2 + Math.sin(clock * 0.31) * w * 0.22, stageTop - 70 + Math.sin(clock * 0.23 + 1) * 50];
  }

  function blink(p, dt) {
    if (p.blinkT < 0) {
      if (clock < p.blinkAt) return 1;
      p.blinkT = 0;
    }
    p.blinkT += dt;
    const u = p.blinkT / 0.16;
    if (u < 1) return 1 - Math.sin(Math.PI * u) * 0.92;
    p.blinkT = -1;
    if (!p.doubled && Math.random() < 0.18) {
      p.doubled = true;
      p.blinkAt = clock + 0.1;
    } else {
      p.doubled = false;
      p.blinkAt = clock + 2.4 + Math.random() * 4.6;
    }
    return 1;
  }

  function frame(now) {
    raf = 0;
    const dt = clamp((now - (last || now)) / 1000, 0, 0.05);
    last = now;
    clock += dt;

    const [tx, ty] = target(now);
    people.forEach((p) => {
      const gx = clamp((tx - p.sx) / 560, -1, 1);
      const gy = clamp((ty - p.sy) / 340, -1, 1);
      const a = 1 - Math.exp(-dt * p.rate);
      p.cx += (gx - p.cx) * a;
      p.cy += (gy - p.cy) * a;
      pose(p, blink(p, dt));
    });

    // Ikut kursor/jari cepat; kembali ke titik istirahat pelan (tanpa patah).
    const [lx, ly] = lightTarget(now);
    const following = pointer.mouse || now < pointer.touchUntil;
    const la = glow.placed ? 1 - Math.exp(-dt * (following ? 11 : 2.2)) : 1;
    placeLight(glow.x + (lx - glow.x) * la, glow.y + (ly - glow.y) * la);
    if (ambient) {
      const touching = now < pointer.touchUntil;
      const goal = touching ? (pointer.x - hero.clientWidth / 2) * 0.3 : 0;
      glow.ax += (goal - glow.ax) * (1 - Math.exp(-dt * 3));
      ambient.style.transform = `translate3d(${f(glow.ax)}px, 0, 0)`;
    }

    raf = requestAnimationFrame(frame);
  }

  function start() {
    if (raf || reduceMotion.matches) return;
    last = 0;
    raf = requestAnimationFrame(frame);
  }

  function stop() {
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    rest();
  }

  function aim(clientX, clientY, touch) {
    const r = hero.getBoundingClientRect();
    pointer.x = clientX - r.left;
    pointer.y = clientY - r.top;
    if (touch) pointer.touchUntil = performance.now() + 2600;
    else pointer.mouse = true;
    if (!raf) placeLight(pointer.x, pointer.y);
  }

  function onPointer(event) {
    if (event.pointerType !== "touch") aim(event.clientX, event.clientY, false);
  }

  // Sentuhan lewat touch events: pointer events bisa dibatalkan browser saat jari menggeser layar.
  function onTouch(event) {
    const t = event.touches[0];
    if (t) aim(t.clientX, t.clientY, true);
  }

  window.addEventListener("pointermove", onPointer, { passive: true });
  window.addEventListener("pointerdown", onPointer, { passive: true });
  window.addEventListener("touchstart", onTouch, { passive: true });
  window.addEventListener("touchmove", onTouch, { passive: true });
  document.addEventListener("mouseout", (event) => {
    if (event.relatedTarget) return;
    pointer.mouse = false;
    if (!raf) placeLight(...lightTarget(performance.now()));
  });

  reduceMotion.addEventListener("change", () => (reduceMotion.matches ? stop() : start()));
  const resizer = new ResizeObserver(layout);
  resizer.observe(hero);
  resizer.observe(copy);
  if (header) resizer.observe(header);
  layout();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(layout);
  start();
}
