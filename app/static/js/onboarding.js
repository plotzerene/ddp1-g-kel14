/* onboarding.js: 3-langkah personalisasi + 2.5D Concave Panoramic Museum Wall (CSS 3D + JS inertia) */
(() => {
  const root = document.getElementById("onboarding-app");
  if (!root) return;

  const isAuthenticated = root.dataset.authenticated === "1";
  const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function parseJsonAttr(val, fallback) {
    try { return JSON.parse(val || "[]"); } catch (e) { return fallback; }
  }

  const state = {
    step: 1,
    age: Math.min(99, Math.max(10, parseInt(root.dataset.initialAge || "20", 10) || 20)),
    city: (root.dataset.initialCity || "JABODETABEK").toUpperCase(),
    genres: new Set(parseJsonAttr(root.dataset.initialGenres, [])),
    likedMovies: parseJsonAttr(root.dataset.initialMovies, []).slice(0, 5),
  };

  const feedbackEl = document.getElementById("ob-feedback");
  const panels = Array.from(root.querySelectorAll("[data-step-panel]"));
  const stepPills = Array.from(root.querySelectorAll("[data-goto-step]"));
  const line1 = document.getElementById("ob-line-1");
  const line2 = document.getElementById("ob-line-2");
  const dockWrap = document.getElementById("ob-dock-wrap");
  const dockSlots = document.getElementById("ob-dock-slots");
  const dockCounter = document.getElementById("ob-dock-counter");
  const dockHint = document.getElementById("ob-dock-hint");
  const submitBtn = document.getElementById("ob-submit-btn");
  const skipBtn = document.getElementById("ob-skip-btn");

  const ageInput = document.getElementById("ob-age-input");
  const ageMinus = document.getElementById("ob-age-minus");
  const agePlus = document.getElementById("ob-age-plus");
  const cityButtons = Array.from(root.querySelectorAll("[data-city-code]"));
  const genreButtons = Array.from(root.querySelectorAll("[data-genre]"));

  function showFeedback(message, isInfo = false) {
    if (!feedbackEl) return;
    feedbackEl.textContent = message || "";
    feedbackEl.classList.toggle("is-info", Boolean(isInfo));
    feedbackEl.hidden = !message;
  }

  function setStep(nextStep) {
    state.step = Math.min(3, Math.max(1, nextStep));
    showFeedback("");
    panels.forEach((p) => {
      const active = Number(p.dataset.stepPanel) === state.step;
      p.hidden = !active;
      p.classList.toggle("is-active", active);
    });
    stepPills.forEach((pill) => {
      const idx = Number(pill.dataset.gotoStep);
      pill.classList.toggle("is-active", idx === state.step);
      pill.classList.toggle("is-done", idx < state.step);
      pill.setAttribute("aria-selected", String(idx === state.step));
    });
    if (line1) line1.classList.toggle("is-filled", state.step >= 2);
    if (line2) line2.classList.toggle("is-filled", state.step >= 3);
    if (dockWrap) dockWrap.hidden = state.step !== 3;
    if (state.step === 3) {
      layoutMuseumCards();
      renderDock();
      if (state.genres.size > 0 && !root.dataset.step3Loaded) {
        root.dataset.step3Loaded = "1";
        loadMovieBatch(false);
      }
    }
  }

  /* ---- Step 1: Age & City ---- */
  function syncAge(val) {
    const digits = String(val || "").replace(/[^0-9]/g, "");
    const parsed = parseInt(digits, 10);
    const clamped = Number.isNaN(parsed) ? 20 : Math.min(99, Math.max(10, parsed));
    state.age = clamped;
    if (ageInput) ageInput.value = String(clamped);
  }
  if (ageInput) {
    ageInput.addEventListener("input", () => {
      ageInput.value = ageInput.value.replace(/[^0-9]/g, "").slice(0, 2);
    });
    ageInput.addEventListener("change", () => syncAge(ageInput.value));
    ageInput.addEventListener("blur", () => syncAge(ageInput.value));
  }
  if (ageMinus) ageMinus.addEventListener("click", () => syncAge(state.age - 1));
  if (agePlus) agePlus.addEventListener("click", () => syncAge(state.age + 1));

  cityButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.city = btn.dataset.cityCode || "JABODETABEK";
      cityButtons.forEach((b) => {
        const selected = b === btn;
        b.classList.toggle("is-selected", selected);
        b.setAttribute("aria-checked", String(selected));
      });
    });
  });

  /* ---- Step 2: Genres ---- */
  genreButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const genre = btn.dataset.genre;
      if (!genre) return;
      if (state.genres.has(genre)) {
        state.genres.delete(genre);
        btn.classList.remove("is-selected");
        btn.setAttribute("aria-pressed", "false");
      } else {
        if (state.genres.size >= 5) {
          showFeedback("Maksimal 5 genre favorit.", true);
          return;
        }
        state.genres.add(genre);
        btn.classList.add("is-selected");
        btn.setAttribute("aria-pressed", "true");
        showFeedback("");
      }
    });
  });

  /* Navigation buttons */
  root.querySelectorAll("[data-next-step]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = Number(btn.dataset.nextStep);
      if (state.step === 1) {
        const parsedAge = parseInt(ageInput ? ageInput.value : String(state.age), 10);
        if (Number.isNaN(parsedAge) || parsedAge < 10 || parsedAge > 99) {
          showFeedback("Masukkan usia antara 10 sampai 99 tahun.");
          return;
        }
        state.age = parsedAge;
      }
      if (state.step === 2 && state.genres.size < 1) {
        showFeedback("Pilih minimal 1 genre favorit dulu.");
        return;
      }
      setStep(target);
    });
  });

  root.querySelectorAll("[data-prev-step]").forEach((btn) => {
    btn.addEventListener("click", () => setStep(Number(btn.dataset.prevStep)));
  });

  stepPills.forEach((pill) => {
    pill.addEventListener("click", () => {
      const target = Number(pill.dataset.gotoStep);
      if (target === 3 && state.genres.size < 1) {
        showFeedback("Pilih minimal 1 genre favorit sebelum lanjut pilih film.");
        return;
      }
      setStep(target);
    });
  });

  /* ---- Step 3: 2.5D Concave Panoramic Wall ---- */
  const stage = document.getElementById("museum-stage");
  const viewport = document.getElementById("museum-viewport");
  const track = document.getElementById("museum-track");
  const prevBtn = document.getElementById("museum-prev");
  const nextBtn = document.getElementById("museum-next");
  const moreMoviesBtn = document.getElementById("ob-more-movies-btn");

  let cards = Array.from(root.querySelectorAll(".museum-card"));
  const movieMetaById = {};
  function indexCardsMeta() {
    cards.forEach((card) => {
      movieMetaById[card.dataset.movieId] = {
        id: card.dataset.movieId,
        title: card.dataset.movieTitle || "",
        poster: card.dataset.moviePoster || "",
      };
    });
  }
  indexCardsMeta();

  let scrollPos = Math.min(4, Math.max(0, Math.floor(cards.length / 4)));
  let targetPos = scrollPos;
  let velocity = 0;
  let hoveredIndex = -1;
  let pointerActive = false;
  let isDragging = false;
  let dragStartX = 0;
  let dragStartY = 0;
  let dragStartPos = 0;
  let pointerDownCard = null;
  let rafId = null;
  let batchSeed = 1;

  function clampPos(val) {
    return Math.max(0, Math.min(Math.max(0, cards.length - 1), val));
  }

  function getLayoutMetrics() {
    const w = window.innerWidth;
    if (w <= 768) {
      return { spacing: 190, maxVisible: 1.8, rotFactor: 12, zQuad: 12 };
    }
    if (w <= 1199) {
      return { spacing: 214, maxVisible: 2.6, rotFactor: 12, zQuad: 14 };
    }
    return { spacing: 236, maxVisible: 3.6, rotFactor: 11, zQuad: 14 };
  }

  function layoutMuseumCards() {
    if (!cards.length) return;
    const { spacing, maxVisible, rotFactor, zQuad } = getLayoutMetrics();

    cards.forEach((card, idx) => {
      const d = idx - scrollPos;
      const absD = Math.abs(d);

      if (absD > maxVisible) {
        card.style.opacity = "0";
        card.style.pointerEvents = "none";
        card.style.visibility = "hidden";
        return;
      }

      card.style.visibility = "visible";
      card.style.pointerEvents = "auto";

      const rotateY = Math.max(-40, Math.min(40, -d * rotFactor));
      const baseZ = Math.round(absD * absD * zQuad);
      const isHovered = idx === hoveredIndex;
      const translateZ = baseZ + (isHovered ? 24 : 0);
      const translateX = d * spacing;
      const baseScale = 0.90 + Math.min(0.10, (1 - Math.min(1, absD / maxVisible)) * 0.10);
      const scale = isHovered ? Math.min(1.04, baseScale + 0.04) : baseScale;
      const opacity = Math.max(0, Math.min(1, 1 - Math.max(0, absD - (maxVisible - 0.75)) / 0.75));
      const zIndex = isHovered ? 200 : Math.round(120 - absD * 12);

      card.style.transform =
        `translate3d(${translateX.toFixed(1)}px, 0px, ${translateZ.toFixed(1)}px) ` +
        `rotateY(${rotateY.toFixed(2)}deg) scale(${scale.toFixed(3)})`;
      card.style.opacity = opacity.toFixed(3);
      card.style.zIndex = String(zIndex);
    });
  }

  function animateLoop() {
    if (reducedMotion) {
      scrollPos = clampPos(targetPos);
      layoutMuseumCards();
      rafId = null;
      return;
    }

    if (!isDragging) {
      if (Math.abs(velocity) > 0.002) {
        targetPos = clampPos(targetPos + velocity);
        velocity *= 0.90;
      } else {
        velocity = 0;
      }
      scrollPos += (targetPos - scrollPos) * 0.14;
    }

    layoutMuseumCards();

    if (isDragging || Math.abs(targetPos - scrollPos) > 0.002 || Math.abs(velocity) > 0.002) {
      rafId = window.requestAnimationFrame(animateLoop);
    } else {
      scrollPos = targetPos;
      layoutMuseumCards();
      rafId = null;
    }
  }

  function kickAnimation() {
    if (!rafId) rafId = window.requestAnimationFrame(animateLoop);
  }

  function toggleMovieSelection(movieId) {
    if (!movieId) return;
    const idx = state.likedMovies.indexOf(movieId);
    if (idx >= 0) {
      state.likedMovies.splice(idx, 1);
      showFeedback("");
    } else {
      if (state.likedMovies.length >= 5) {
        showFeedback("Kamu sudah memilih 5 film favorit. Hapus salah satu untuk mengganti.", true);
        return;
      }
      state.likedMovies.push(movieId);
      showFeedback("");
    }
    syncCardSelectionUI();
    renderDock();
  }

  function syncCardSelectionUI() {
    const selectedSet = new Set(state.likedMovies);
    cards.forEach((card) => {
      const isSelected = selectedSet.has(card.dataset.movieId);
      card.classList.toggle("is-selected", isSelected);
      card.setAttribute("aria-pressed", String(isSelected));
    });
  }

  function renderDock() {
    if (!dockSlots) return;
    dockSlots.innerHTML = "";
    for (let i = 0; i < 5; i += 1) {
      const slot = document.createElement("div");
      const movieId = state.likedMovies[i];
      slot.className = "ob-dock-slot" + (movieId ? " is-filled" : "");
      if (movieId && movieMetaById[movieId]) {
        const meta = movieMetaById[movieId];
        const img = document.createElement("img");
        img.src = meta.poster;
        img.alt = meta.title;
        slot.appendChild(img);

        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "ob-dock-slot__remove";
        rm.setAttribute("aria-label", `Hapus ${meta.title}`);
        rm.textContent = "×";
        rm.addEventListener("click", () => toggleMovieSelection(movieId));
        slot.appendChild(rm);
      }
      dockSlots.appendChild(slot);
    }

    const count = state.likedMovies.length;
    if (dockCounter) dockCounter.textContent = `${count}/5 terpilih`;
    if (dockHint) {
      dockHint.textContent = count < 3
        ? `Pilih ${3 - count} film lagi`
        : "Siap melihat rekomendasi film";
    }
    if (submitBtn) submitBtn.disabled = count < 3;
  }

  function bindCardEvents() {
    cards.forEach((card, idx) => {
      card.addEventListener("mouseenter", () => {
        hoveredIndex = idx;
        kickAnimation();
      });
      card.addEventListener("mouseleave", () => {
        if (hoveredIndex === idx) hoveredIndex = -1;
        kickAnimation();
      });
      card.addEventListener("focus", () => {
        hoveredIndex = idx;
        kickAnimation();
      });
      card.addEventListener("blur", () => {
        if (hoveredIndex === idx) hoveredIndex = -1;
        kickAnimation();
      });
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          toggleMovieSelection(card.dataset.movieId);
        }
      });
    });
  }
  bindCardEvents();

  async function loadMovieBatch(useShuffle = false) {
    if (!track) return;
    const genresParam = encodeURIComponent(Array.from(state.genres).join(","));
    const seedParam = useShuffle ? `&seed=${batchSeed++}` : "";
    try {
      const res = await fetch(`/api/onboarding/movies?genres=${genresParam}&limit=32${seedParam}`);
      const data = await res.json();
      if (!res.ok || !data.ok || !Array.isArray(data.movies) || !data.movies.length) return;
      const selectedSet = new Set(state.likedMovies);
      track.innerHTML = "";
      data.movies.forEach((m, idx) => {
        const isLiked = selectedSet.has(m.id);
        const article = document.createElement("article");
        article.className = "museum-card" + (isLiked ? " is-selected" : "");
        article.dataset.movieId = m.id;
        article.dataset.movieTitle = m.title;
        article.dataset.moviePoster = m.poster_url;
        article.dataset.index = String(idx);
        article.tabIndex = 0;
        article.setAttribute("role", "button");
        article.setAttribute("aria-pressed", String(isLiked));
        const hasRating = m.imdb_rating !== null && m.imdb_rating !== undefined && Number(m.imdb_rating) > 0;
        article.setAttribute("aria-label", hasRating ? `Pilih ${m.title} (${m.year}), rating ${m.imdb_rating}` : `Pilih ${m.title} (${m.year})`);
        const ratingBadge = hasRating ? `<span class="museum-card__rating num">&#9733; ${m.imdb_rating}</span>` : "";
        article.innerHTML =
          `<div class="museum-card__frame">` +
          `<img class="museum-card__img" src="${m.poster_url}" alt="Poster ${m.title.replace(/"/g, "&quot;")}" width="220" height="330" draggable="false">` +
          `<span class="museum-card__check" aria-hidden="true">&#10003;</span>` +
          `<div class="museum-card__scrim">` +
          `<div class="museum-card__badges">${ratingBadge}<span class="museum-card__year num">${m.year}</span></div>` +
          `<h3 class="museum-card__title"></h3>` +
          `<p class="museum-card__genres"></p>` +
          `</div></div>`;
        article.querySelector(".museum-card__title").textContent = m.title;
        article.querySelector(".museum-card__genres").textContent = (m.genres || []).join(" · ");
        track.appendChild(article);
      });
      cards = Array.from(track.querySelectorAll(".museum-card"));
      indexCardsMeta();
      bindCardEvents();
      hoveredIndex = -1;
      scrollPos = Math.min(4, Math.max(0, Math.floor(cards.length / 4)));
      targetPos = scrollPos;
      layoutMuseumCards();
      syncCardSelectionUI();
    } catch (e) {}
  }

  if (moreMoviesBtn) {
    moreMoviesBtn.addEventListener("click", () => loadMovieBatch(true));
  }

  if (viewport) {
    let lastClientX = 0;
    viewport.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.pointerType === "mouse") return;
      pointerActive = true;
      isDragging = false;
      dragStartX = e.clientX;
      dragStartY = e.clientY;
      lastClientX = e.clientX;
      dragStartPos = scrollPos;
      pointerDownCard = e.target.closest(".museum-card");
      velocity = 0;
    });

    window.addEventListener("pointermove", (e) => {
      if (!pointerActive) return;
      const dx = e.clientX - dragStartX;
      const dy = e.clientY - dragStartY;
      if (!isDragging) {
        if (Math.hypot(dx, dy) <= 8) return;
        isDragging = true;
        viewport.classList.add("is-dragging");
      }
      const stepPx = getLayoutMetrics().spacing;
      const delta = (lastClientX - e.clientX) / stepPx;
      lastClientX = e.clientX;
      scrollPos = clampPos(dragStartPos - dx / stepPx);
      targetPos = scrollPos;
      velocity = delta * 0.85;
      kickAnimation();
    });

    window.addEventListener("pointerup", () => {
      if (!pointerActive) return;
      const wasDragging = isDragging;
      const clickedCard = pointerDownCard;
      pointerActive = false;
      isDragging = false;
      pointerDownCard = null;
      viewport.classList.remove("is-dragging");
      if (!wasDragging && clickedCard && clickedCard.dataset.movieId) {
        toggleMovieSelection(clickedCard.dataset.movieId);
      } else if (wasDragging) {
        kickAnimation();
      }
    });

    window.addEventListener("pointercancel", () => {
      pointerActive = false;
      isDragging = false;
      pointerDownCard = null;
      viewport.classList.remove("is-dragging");
    });

    viewport.addEventListener("wheel", (e) => {
      const delta = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      if (Math.abs(delta) < 1) return;
      e.preventDefault();
      targetPos = clampPos(targetPos + delta * 0.0045);
      kickAnimation();
    }, { passive: false });
  }

  if (prevBtn) {
    prevBtn.addEventListener("click", () => {
      targetPos = clampPos(Math.round(targetPos) - 1);
      kickAnimation();
    });
  }
  if (nextBtn) {
    nextBtn.addEventListener("click", () => {
      targetPos = clampPos(Math.round(targetPos) + 1);
      kickAnimation();
    });
  }

  if (stage) {
    stage.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        targetPos = clampPos(Math.round(targetPos) - 1);
        kickAnimation();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        targetPos = clampPos(Math.round(targetPos) + 1);
        kickAnimation();
      }
    });
  }

  window.addEventListener("resize", () => {
    if (state.step === 3) layoutMuseumCards();
  });

  /* ---- Submit & Skip ---- */
  if (submitBtn) {
    submitBtn.addEventListener("click", async () => {
      submitBtn.disabled = true;
      submitBtn.textContent = "Menyimpan pilihan...";
      try {
        const res = await fetch("/api/onboarding/preferences", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({
            age: state.age,
            city: state.city,
            favorite_genres: Array.from(state.genres),
            liked_movie_ids: state.likedMovies,
          }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          showFeedback((data && data.error) || "Gagal menyimpan pilihan.");
          submitBtn.disabled = false;
          submitBtn.textContent = "Simpan & Lihat Rekomendasi";
          return;
        }
        try { localStorage.setItem("titiket-city", state.city); } catch (e) {}
        window.location.href = data.redirect || "/home";
      } catch (err) {
        showFeedback("Koneksi terganggu. Coba lagi sebentar.");
        submitBtn.disabled = false;
        submitBtn.textContent = "Simpan & Lihat Rekomendasi";
      }
    });
  }

  if (skipBtn) {
    skipBtn.addEventListener("click", async () => {
      try {
        await fetch("/api/onboarding/skip", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({}),
        });
      } catch (e) {}
      window.location.href = "/home";
    });
  }

  const resetBtn = document.getElementById("ob-reset-btn");
  if (resetBtn) {
    resetBtn.addEventListener("click", async () => {
      resetBtn.disabled = true;
      try {
        await fetch("/api/onboarding/reset", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({}),
        });
      } catch (e) {}
      try { localStorage.removeItem("titiket-city"); } catch (e) {}
      window.location.href = "/onboarding";
    });
  }

  syncCardSelectionUI();
  renderDock();
  setStep(1);
})();
