/* Interaksi Landing Page titiket.com sesuai Artboard FigCraft 01_Home. */

(() => {
  const REMIND_STORAGE_KEY = "titiket-reminders";

  /* 0. Auto-Onboarding untuk akun baru (state === "unset") & Demo Reset */
  const catalogSection = document.getElementById("catalog-section");
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get("demo_reset") === "1") {
    try { localStorage.removeItem("titiket-city"); } catch (e) {}
  }

  function checkAutoOnboarding() {
    const isLoggedIn = document.body && document.body.dataset.authenticated === "1";
    const obState = catalogSection ? catalogSection.dataset.onboardingState : "";
    if (isLoggedIn && obState === "unset") {
      window.location.replace("/onboarding");
      return true;
    }
    return false;
  }

  if (checkAutoOnboarding()) return;

  if (document.body && typeof MutationObserver !== "undefined") {
    let prevAuth = document.body.dataset.authenticated;
    const authObserver = new MutationObserver(async () => {
      const nextAuth = document.body.dataset.authenticated;
      if (prevAuth !== "1" && nextAuth === "1") {
        prevAuth = nextAuth;
        try {
          const res = await fetch("/api/onboarding/status", { headers: { Accept: "application/json" } });
          const data = await res.json();
          if (res.ok && data && data.state === "unset") {
            window.location.replace("/onboarding");
          }
        } catch (e) {}
      } else {
        prevAuth = nextAuth;
      }
    });
    authObserver.observe(document.body, { attributes: true, attributeFilter: ["data-authenticated"] });
  }

  document.querySelectorAll("[data-demo-reset]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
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
  });

  /* 1. Helper Toast Ringan */
  const toastRegion = document.getElementById("toast-region");
  function showToast(message) {
    if (!toastRegion) return;
    const item = document.createElement("div");
    item.className = "toast toast--info";
    item.textContent = message;
    toastRegion.appendChild(item);
    window.setTimeout(() => {
      item.remove();
    }, 2800);
  }

  /* 3. Featured Mini Carousel */
  const carousel = document.getElementById("promo");
  const track = document.getElementById("promo-track");
  const prevBtn = document.getElementById("promo-prev");
  const nextBtn = document.getElementById("promo-next");
  const dotsWrap = document.getElementById("promo-dots");

  if (track) {
    const slides = Array.from(track.querySelectorAll(".featured-slide"));
    const dotButtons = [];
    let activeSlide = 0;

    function getStepSize() {
      if (!slides.length) return 380;
      const firstWidth = slides[0].getBoundingClientRect().width || 360;
      const style = window.getComputedStyle(track);
      const gap = parseFloat(style.columnGap || style.gap || "16") || 16;
      return firstWidth + gap;
    }

    function setActiveDot(index) {
      activeSlide = Math.max(0, Math.min(index, slides.length - 1));
      dotButtons.forEach((dot, idx) => {
        const isCurrent = idx === activeSlide;
        dot.classList.toggle("is-active", isCurrent);
        dot.setAttribute("aria-current", isCurrent ? "true" : "false");
      });
    }

    function scrollToSlide(index) {
      if (!slides.length) return;
      const targetIndex = ((index % slides.length) + slides.length) % slides.length;
      const step = getStepSize();
      const maxScroll = Math.max(0, track.scrollWidth - track.clientWidth);
      const targetLeft = Math.min(maxScroll, Math.round(targetIndex * step));
      track.scrollTo({ left: targetLeft, behavior: "smooth" });
      setActiveDot(targetIndex);
    }

    if (dotsWrap && slides.length > 1) {
      slides.forEach((_, idx) => {
        const dot = document.createElement("button");
        dot.type = "button";
        dot.className = idx === 0 ? "promo__dot is-active" : "promo__dot";
        dot.setAttribute("aria-current", idx === 0 ? "true" : "false");
        dot.setAttribute("aria-label", `Sorotan ${idx + 1}`);
        dot.addEventListener("click", () => scrollToSlide(idx));
        dotsWrap.appendChild(dot);
        dotButtons.push(dot);
      });
    }

    if (prevBtn) {
      prevBtn.addEventListener("click", () => {
        if (track.scrollLeft <= 8) {
          track.scrollTo({ left: Math.max(0, track.scrollWidth - track.clientWidth), behavior: "smooth" });
          setActiveDot(slides.length - 1);
          return;
        }
        scrollToSlide(Math.max(0, activeSlide - 1));
      });
    }

    if (nextBtn) {
      nextBtn.addEventListener("click", () => {
        const atEnd = track.scrollLeft + track.clientWidth >= track.scrollWidth - 8;
        if (atEnd) {
          track.scrollTo({ left: 0, behavior: "smooth" });
          setActiveDot(0);
          return;
        }
        scrollToSlide(activeSlide + 1);
      });
    }

    let scrollTick = null;
    track.addEventListener("scroll", () => {
      if (scrollTick) window.cancelAnimationFrame(scrollTick);
      scrollTick = window.requestAnimationFrame(() => {
        const step = getStepSize();
        const approxIndex = Math.round(track.scrollLeft / Math.max(1, step));
        setActiveDot(approxIndex);
      });
    }, { passive: true });

    const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!reducedMotion && slides.length > 1) {
      let paused = false;
      const pause = () => { paused = true; };
      const resume = () => { paused = false; };
      if (carousel) {
        carousel.addEventListener("mouseenter", pause);
        carousel.addEventListener("mouseleave", resume);
        carousel.addEventListener("focusin", pause);
        carousel.addEventListener("focusout", resume);
      }
      window.setInterval(() => {
        if (paused || document.hidden) return;
        const atEnd = track.scrollLeft + track.clientWidth >= track.scrollWidth - 8;
        if (atEnd) {
          track.scrollTo({ left: 0, behavior: "smooth" });
          setActiveDot(0);
        } else {
          scrollToSlide(activeSlide + 1);
        }
      }, 6500);
    }
  }

  /* 4. Filter, Genre Dropdown, Sort Toggle, FLIP Animation & Expand ("Lagi tayang" + "Coming Soon") */
  const searchInput = document.getElementById("catalog-search");
  const nowPlayingChips = Array.from(document.querySelectorAll('[data-filter-group="now-playing"] .filter-chip'));
  const comingSoonChips = Array.from(document.querySelectorAll('[data-filter-group="coming-soon"] .filter-chip'));
  const expandBtn = document.getElementById("now-playing-expand");
  const nowPlayingGrid = document.getElementById("now-playing-grid");
  const comingSoonGrid = document.getElementById("coming-soon-grid");
  const nowPlayingCards = Array.from(document.querySelectorAll('.poster-card[data-grid="now-playing"]'));
  const comingSoonCards = Array.from(document.querySelectorAll('.poster-card[data-grid="coming-soon"]'));
  const emptyState = document.getElementById("catalog-empty");
  const genreToggle = document.getElementById("genre-filter-toggle");
  const genreMenu = document.getElementById("genre-filter-menu");
  const genreLabel = document.getElementById("genre-filter-label");
  const genreOptions = Array.from(document.querySelectorAll("[data-genre-opt]"));
  const sortToggle = document.getElementById("now-playing-sort-toggle");
  const obBannerSkip = document.getElementById("ob-banner-skip");
  const obInviteBanner = document.getElementById("onboarding-invite-banner");
  const subtleTasteBtn = document.getElementById("subtle-taste-btn");
  const prefersReducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const state = {
    nowPlayingFilter: "all",
    nowPlayingGenre: "all",
    comingSoonFilter: "all",
    expandedNowPlaying: false,
    sortMode: sortToggle ? (sortToggle.dataset.sortMode || "recommended") : "popular",
    searchQuery: searchInput ? searchInput.value : "",
  };

  function syncChipGroup(chips, activeValue) {
    chips.forEach((chip) => {
      const isMatch = chip.dataset.filter === activeValue;
      chip.setAttribute("aria-pressed", String(isMatch));
    });
  }

  function matchesQuickFilter(card, filterKey, genreKey = "all") {
    if (genreKey && genreKey !== "all") {
      if (!(card.dataset.genres || "").toLowerCase().includes(genreKey.toLowerCase())) {
        return false;
      }
    }
    if (!filterKey || filterKey === "all") return true;
    if (filterKey.startsWith("genre:")) {
      const targetGenre = filterKey.slice(6).toLowerCase();
      return (card.dataset.genres || "").toLowerCase().includes(targetGenre);
    }
    if (filterKey === "film" || filterKey === "nearby") return card.dataset.kind === "film";
    if (filterKey === "concert") return card.dataset.kind === "concert";
    if (filterKey === "imax") return (card.dataset.formats || "").includes("xxi-imax");
    if (filterKey === "today") return (card.dataset.days || "").includes("today");
    if (filterKey === "tomorrow") return (card.dataset.days || "").includes("tomorrow");
    return card.dataset.kind === filterKey;
  }

  function runWithFlip(gridEl, cardsList, mutateFn) {
    if (!gridEl || prefersReducedMotion) {
      mutateFn();
      return;
    }
    const firstRects = new Map();
    cardsList.forEach((el) => {
      if (!el.hidden && el.offsetParent !== null) {
        firstRects.set(el, el.getBoundingClientRect());
      }
    });

    mutateFn();

    cardsList.forEach((el) => {
      if (el.hidden || el.offsetParent === null) return;
      const last = el.getBoundingClientRect();
      const first = firstRects.get(el);
      if (first) {
        const dx = first.left - last.left;
        const dy = first.top - last.top;
        if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) {
          el.animate(
            [
              { transform: `translate3d(${dx}px, ${dy}px, 0)` },
              { transform: "translate3d(0, 0, 0)" },
            ],
            { duration: 300, easing: "cubic-bezier(0.22, 1, 0.36, 1)" }
          );
        }
      } else {
        el.animate(
          [
            { opacity: 0, transform: "scale(0.96)" },
            { opacity: 1, transform: "scale(1)" },
          ],
          { duration: 280, easing: "cubic-bezier(0.22, 1, 0.36, 1)" }
        );
      }
    });
  }

  function applyCatalogState(animate = false) {
    const mutate = () => {
      const query = state.searchQuery.trim().toLowerCase();
      const revealExtra =
        state.expandedNowPlaying ||
        Boolean(query) ||
        state.nowPlayingFilter !== "all" ||
        state.nowPlayingGenre !== "all";
      let visibleNowCount = 0;

      nowPlayingCards.forEach((card) => {
        const isExtra = card.dataset.extra === "true";
        card.classList.toggle("is-revealed", isExtra && revealExtra);

        const matchesFilter = matchesQuickFilter(card, state.nowPlayingFilter, state.nowPlayingGenre);
        const haystack = (card.dataset.search || "").toLowerCase();
        const matchesSearch = !query || haystack.includes(query);
        const visible = matchesFilter && matchesSearch && (!isExtra || revealExtra);

        card.hidden = !matchesFilter || !matchesSearch;
        if (visible) visibleNowCount += 1;
      });

      let visibleSoonCount = 0;
      comingSoonCards.forEach((card) => {
        const matchesFilter = matchesQuickFilter(card, state.comingSoonFilter, "all");
        const haystack = (card.dataset.search || "").toLowerCase();
        const matchesSearch = !query || haystack.includes(query);
        const isVisible = matchesFilter && matchesSearch;
        card.hidden = !isVisible;
        if (isVisible) visibleSoonCount += 1;
      });

      if (nowPlayingGrid) {
        nowPlayingGrid.dataset.visibleCount = String(visibleNowCount);
      }
      if (comingSoonGrid) {
        comingSoonGrid.dataset.visibleCount = String(visibleSoonCount);
      }
      if (emptyState) {
        emptyState.hidden = visibleNowCount > 0;
      }
      if (expandBtn) {
        expandBtn.setAttribute("aria-expanded", String(state.expandedNowPlaying));
        const labelSpan = expandBtn.querySelector("span");
        if (labelSpan) {
          labelSpan.textContent = state.expandedNowPlaying ? "Ringkas" : "Lihat semua \u203A";
        }
      }
    };

    if (animate) {
      runWithFlip(nowPlayingGrid, nowPlayingCards, mutate);
    } else {
      mutate();
    }
  }

  nowPlayingChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      state.nowPlayingFilter = chip.dataset.filter || "all";
      syncChipGroup(nowPlayingChips, state.nowPlayingFilter);
      applyCatalogState(true);
    });
  });

  if (genreToggle && genreMenu) {
    const closeGenreMenu = () => {
      genreMenu.hidden = true;
      genreToggle.setAttribute("aria-expanded", "false");
    };
    genreToggle.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = genreMenu.hidden;
      genreMenu.hidden = !willOpen;
      genreToggle.setAttribute("aria-expanded", String(willOpen));
    });
    genreOptions.forEach((opt) => {
      opt.addEventListener("click", () => {
        const val = opt.dataset.genreOpt || "all";
        state.nowPlayingGenre = val;
        genreOptions.forEach((o) => {
          const active = o === opt;
          o.classList.toggle("is-active", active);
          o.setAttribute("aria-selected", String(active));
        });
        if (genreLabel) {
          genreLabel.textContent = val === "all" ? "Genre" : opt.textContent.trim();
        }
        genreToggle.setAttribute("aria-pressed", String(val !== "all"));
        closeGenreMenu();
        applyCatalogState(true);
      });
    });
    document.addEventListener("click", (e) => {
      if (!genreMenu.hidden && !genreMenu.contains(e.target) && e.target !== genreToggle) {
        closeGenreMenu();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !genreMenu.hidden) closeGenreMenu();
    });
  }

  if (sortToggle && nowPlayingGrid) {
    sortToggle.addEventListener("click", () => {
      const nextMode = state.sortMode === "recommended" ? "popular" : "recommended";
      state.sortMode = nextMode;
      sortToggle.dataset.sortMode = nextMode;
      sortToggle.setAttribute("aria-pressed", String(nextMode === "recommended"));
      sortToggle.textContent = nextMode === "recommended" ? "Urutan: Sesuai Seleramu" : "Urutan: Terpopuler";

      runWithFlip(nowPlayingGrid, nowPlayingCards, () => {
        const sorted = [...nowPlayingCards].sort((a, b) => {
          if (nextMode === "recommended") {
            return Number(b.dataset.matchScore || 0) - Number(a.dataset.matchScore || 0);
          }
          return Number(a.dataset.defaultOrder || 0) - Number(b.dataset.defaultOrder || 0);
        });
        sorted.forEach((card, idx) => {
          card.dataset.extra = idx >= 10 ? "true" : "false";
          card.classList.toggle("is-extra-card", idx >= 10);
          nowPlayingGrid.appendChild(card);
        });
        applyCatalogState(false);
      });
    });
  }

  if (obBannerSkip) {
    obBannerSkip.addEventListener("click", async () => {
      try {
        await fetch("/api/onboarding/skip", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({}),
        });
      } catch (e) {}
      if (obInviteBanner) obInviteBanner.hidden = true;
      if (subtleTasteBtn) subtleTasteBtn.hidden = false;
    });
  }

  comingSoonChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      state.comingSoonFilter = chip.dataset.filter || "all";
      syncChipGroup(comingSoonChips, state.comingSoonFilter);
      runWithFlip(comingSoonGrid, comingSoonCards, () => applyCatalogState(false));
    });
  });

  if (expandBtn) {
    expandBtn.addEventListener("click", () => {
      state.expandedNowPlaying = !state.expandedNowPlaying;
      applyCatalogState(true);
    });
  }

  if (searchInput) {
    const heroQuickSearch = document.getElementById("hero-quick-search");
    const heroQuickForm = document.getElementById("hero-quick-search-form");
    const onSearch = (sourceEl) => {
      const val = (sourceEl ? sourceEl.value : searchInput.value) || "";
      state.searchQuery = val;
      if (sourceEl !== searchInput) searchInput.value = val;
      if (heroQuickSearch && sourceEl !== heroQuickSearch) heroQuickSearch.value = val;
      applyCatalogState();
    };
    searchInput.addEventListener("input", () => onSearch(searchInput));
    searchInput.addEventListener("search", () => onSearch(searchInput));
    if (heroQuickSearch) {
      heroQuickSearch.addEventListener("input", () => onSearch(heroQuickSearch));
      heroQuickSearch.addEventListener("search", () => onSearch(heroQuickSearch));
    }
    if (heroQuickForm) {
      heroQuickForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const catalogSec = document.getElementById("lagi-tayang");
        if (catalogSec) catalogSec.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
    if (state.searchQuery.trim()) {
      applyCatalogState();
    }

    /* Placeholder berganti tiap 3 detik dengan efek pudar (CSS di landing.css).
       Label aksesibel tetap aria-label statis; placeholder hanya contoh pencarian.
       Berhenti saat kolom fokus/terisi atau tab tidak terlihat. */
    const dynamicTitles = nowPlayingCards
      .slice(0, 6)
      .map((c) => {
        const t = c.querySelector(".poster-card__title");
        return t ? `Cari film ${t.textContent.trim()}...` : "";
      })
      .filter(Boolean);
    const SEARCH_HINTS = dynamicTitles.length
      ? [...dynamicTitles, "Cari konser Coldplay di GBK...", "Cari bioskop Studio IMAX..."]
      : ["Cari film terbaru di XXI...", "Cari konser Coldplay di GBK...", "Cari bioskop Studio IMAX..."];
    const HINT_FADE_MS = 220;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let hintIndex = 0;
    searchInput.placeholder = SEARCH_HINTS[hintIndex];

    window.setInterval(() => {
      if (document.hidden || document.activeElement === searchInput || searchInput.value) return;
      hintIndex = (hintIndex + 1) % SEARCH_HINTS.length;
      if (reduceMotion.matches) {
        searchInput.placeholder = SEARCH_HINTS[hintIndex];
        return;
      }
      searchInput.classList.add("is-hint-out");
      window.setTimeout(() => {
        searchInput.placeholder = SEARCH_HINTS[hintIndex];
        searchInput.classList.remove("is-hint-out");
      }, HINT_FADE_MS);
    }, 3000);
  }

  /* 5. 5 Category Quick Actions + Modal Info ("titiket.food" & "Sewa Tempat") */
  const quickCats = Array.from(document.querySelectorAll(".quick-cat[data-category]"));
  const quickInfoModal = document.getElementById("quick-info-modal");
  const quickInfoTitle = document.getElementById("quick-info-title");
  const quickInfoClose = document.getElementById("quick-info-close");
  const quickInfoFood = document.getElementById("quick-info-food");
  const quickInfoSewa = document.getElementById("quick-info-sewa");
  const nowPlayingSection = document.getElementById("lagi-tayang");

  function openQuickInfo(mode) {
    if (!quickInfoModal || !quickInfoFood || !quickInfoSewa || !quickInfoTitle) return;
    if (mode === "food") {
      quickInfoTitle.textContent = "titiket.food \u2022 Pre-Order Bioskop";
      quickInfoFood.hidden = false;
      quickInfoSewa.hidden = true;
    } else {
      quickInfoTitle.textContent = "Sewa Tempat & Studio Bioskop";
      quickInfoFood.hidden = true;
      quickInfoSewa.hidden = false;
    }
    if (typeof quickInfoModal.showModal === "function") {
      quickInfoModal.showModal();
    }
  }

  quickCats.forEach((btn) => {
    btn.addEventListener("click", () => {
      const cat = btn.dataset.category || "";
      quickCats.forEach((item) => item.setAttribute("aria-pressed", String(item === btn)));

      if (cat === "bioskop" || cat === "film") {
        state.nowPlayingFilter = "film";
        syncChipGroup(nowPlayingChips, "film");
        applyCatalogState();
        if (nowPlayingSection) {
          nowPlayingSection.scrollIntoView({ behavior: "smooth", block: "start" });
        }
        return;
      }

      if (cat === "konser" || cat === "konser-musik") {
        state.nowPlayingFilter = "concert";
        syncChipGroup(nowPlayingChips, "concert");
        applyCatalogState();
        if (nowPlayingSection) {
          nowPlayingSection.scrollIntoView({ behavior: "smooth", block: "start" });
        }
        return;
      }

      if (cat === "food" || cat === "sewa") {
        openQuickInfo(cat);
      }
    });
  });

  if (quickInfoClose && quickInfoModal) {
    quickInfoClose.addEventListener("click", () => quickInfoModal.close());
    quickInfoModal.addEventListener("click", (event) => {
      if (event.target === quickInfoModal) quickInfoModal.close();
    });
  }

  /* 6. "Ingatkan Saya" Toggle Persistence (Coming Soon) */
  const remindButtons = Array.from(document.querySelectorAll(".remind-btn[data-remind-id]"));
  let savedReminders = new Set();

  try {
    const raw = JSON.parse(localStorage.getItem(REMIND_STORAGE_KEY) || "[]");
    if (Array.isArray(raw)) {
      savedReminders = new Set(raw);
    }
  } catch {
    savedReminders = new Set();
  }

  function renderRemindButton(btn) {
    const id = btn.dataset.remindId || "";
    const active = savedReminders.has(id);
    btn.setAttribute("aria-pressed", String(active));
    const label = btn.querySelector("span");
    if (label) {
      label.textContent = active ? "Pengingat Aktif \u2713" : "Ingatkan Saya";
    }
  }

  remindButtons.forEach((btn) => {
    renderRemindButton(btn);
    btn.addEventListener("click", () => {
      const id = btn.dataset.remindId || "";
      const title = btn.dataset.remindTitle || "judul ini";
      if (!id) return;

      if (savedReminders.has(id)) {
        savedReminders.delete(id);
        showToast(`Pengingat untuk ${title} dimatikan.`);
      } else {
        savedReminders.add(id);
        showToast(`Kami akan mengingatkan saat tiket ${title} tersedia.`);
      }

      try {
        localStorage.setItem(REMIND_STORAGE_KEY, JSON.stringify(Array.from(savedReminders)));
      } catch {
        /* Abaikan */
      }
      renderRemindButton(btn);
    });
  });

  /* 7. Modal Trailer Native & YouTube Resmi */
  const trailerDialog = document.getElementById("trailer-dialog");
  const trailerTitle = document.getElementById("trailer-title");
  const trailerVideo = document.getElementById("trailer-video");
  const trailerEmbedFrame = document.getElementById("trailer-embed-frame");
  const trailerClose = document.getElementById("landing-trailer-close");

  if (trailerDialog && (trailerVideo || trailerEmbedFrame)) {
    function stopLandingTrailer() {
      if (trailerVideo) {
        trailerVideo.pause();
        try {
          trailerVideo.currentTime = 0;
        } catch {
          /* Abaikan jika metadata belum termuat */
        }
        trailerVideo.removeAttribute("src");
        trailerVideo.load();
        trailerVideo.hidden = true;
      }
      if (trailerEmbedFrame) {
        trailerEmbedFrame.src = "";
        trailerEmbedFrame.hidden = true;
      }
    }

    function closeLandingTrailer() {
      stopLandingTrailer();
      if (typeof trailerDialog.close === "function" && trailerDialog.open) {
        trailerDialog.close();
      } else {
        trailerDialog.removeAttribute("open");
      }
    }

    document.querySelectorAll("[data-trailer], [data-trailer-embed]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const src = btn.dataset.trailer || "";
        const embed = btn.dataset.trailerEmbed || "";
        const title = btn.dataset.title || "Film";
        if (!src && !embed) return;
        stopLandingTrailer();
        if (trailerTitle) trailerTitle.textContent = `Trailer: ${title}`;
        if (embed && trailerEmbedFrame) {
          const sep = embed.includes("?") ? "&" : "?";
          trailerEmbedFrame.hidden = false;
          trailerEmbedFrame.src = `${embed}${sep}autoplay=1&rel=0`;
        } else if (src && trailerVideo) {
          trailerVideo.hidden = false;
          trailerVideo.src = src;
        }
        if (typeof trailerDialog.showModal === "function") {
          trailerDialog.showModal();
        } else {
          trailerDialog.setAttribute("open", "open");
        }
        if (!embed && src && trailerVideo) {
          trailerVideo.play().catch(() => {});
        }
      });
    });

    if (trailerClose) {
      trailerClose.addEventListener("click", (event) => {
        event.preventDefault();
        closeLandingTrailer();
      });
    }

    trailerDialog.addEventListener("click", (event) => {
      if (event.target === trailerDialog) closeLandingTrailer();
    });

    trailerDialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      closeLandingTrailer();
    });

    trailerDialog.addEventListener("close", stopLandingTrailer);

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && (trailerDialog.open || trailerDialog.hasAttribute("open"))) {
        event.preventDefault();
        closeLandingTrailer();
      }
    });
  }

  /* 8. Official Merchandise Filter & Home-Delivery Cart */
  const merchFilters = Array.from(document.querySelectorAll("[data-merch-filter]"));
  const merchCards = Array.from(document.querySelectorAll(".merch-card[data-merch-category]"));
  merchFilters.forEach((chip) => {
    chip.addEventListener("click", () => {
      const target = chip.dataset.merchFilter || "all";
      merchFilters.forEach((btn) => btn.setAttribute("aria-pressed", String(btn === chip)));
      merchCards.forEach((card) => {
        card.hidden = target !== "all" && card.dataset.merchCategory !== target;
      });
    });
  });

  document.querySelectorAll("[data-merch-add]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const itemId = btn.dataset.merchAdd;
      const itemName = btn.dataset.merchName || "Merchandise";
      if (!itemId) return;
      try {
        const res = await fetch("/api/merch-cart/add", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ item_id: itemId, delta: 1 }),
        });
        const data = await res.json();
        if (data.ok) {
          document.querySelectorAll("[data-cart-count]").forEach((badge) => {
            badge.textContent = String(data.cart_count);
            badge.hidden = !data.cart_count;
          });
          showToast(`${itemName} ditambahkan ke keranjang pengiriman rumah.`);
        }
      } catch {
        showToast("Gagal menambahkan merchandise ke keranjang.");
      }
    });
  });

  applyCatalogState();
})();
