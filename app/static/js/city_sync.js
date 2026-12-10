/* city_sync.js: Sinkronisasi tunggal pemilih kota (Modal Lokasi Kamu -> Navbar, Hero, Onboarding, Jadwal XXI) */
(() => {
  const VALID_CITIES = new Set([
    "JABODETABEK",
    "BANDUNG",
    "SURABAYA",
    "MALANG",
    "YOGYAKARTA",
    "MAKASSAR",
  ]);

  function normalizeCity(val) {
    const clean = String(val || "").trim().toUpperCase();
    return VALID_CITIES.has(clean) ? clean : "JABODETABEK";
  }

  function readSavedCity() {
    const serverCity = document.body && document.body.dataset ? document.body.dataset.userCity : "";
    if (serverCity && VALID_CITIES.has(serverCity.trim().toUpperCase())) {
      return serverCity.trim().toUpperCase();
    }
    try {
      const stored = localStorage.getItem("titiket-city");
      if (stored && VALID_CITIES.has(stored.trim().toUpperCase())) {
        return stored.trim().toUpperCase();
      }
    } catch (e) {}
    return "JABODETABEK";
  }

  function syncCityUI(city) {
    const code = normalizeCity(city);
    document.querySelectorAll("[data-city-label]").forEach((el) => {
      el.textContent = code;
    });
    const activeBadge = document.getElementById("location-sheet-active-city");
    if (activeBadge) activeBadge.textContent = code;

    const locModal = document.getElementById("location-sheet-modal");
    if (locModal) {
      locModal.querySelectorAll("[data-location-choice]").forEach((btn) => {
        const selected = btn.getAttribute("data-location-choice") === code;
        btn.classList.toggle("is-selected", selected);
        btn.setAttribute("aria-checked", String(selected));
      });
    }

    const hiddenSelect = document.getElementById("city-selector");
    if (hiddenSelect) hiddenSelect.value = code;

    /* Sinkronkan kartu kota di /onboarding jika sedang terbuka */
    const obCityBtn = document.querySelector(`#onboarding-app [data-city-code="${code}"]`);
    if (obCityBtn && !obCityBtn.classList.contains("is-selected")) {
      obCityBtn.click();
    }

    /* Sinkronkan filter kota jadwal Cinema XXI di /movie/<slug> jika ada */
    const movieCitySelect = document.getElementById("filter-city")
      || document.getElementById("schedule-city-filter")
      || document.querySelector("[data-schedule-city-select]");
    if (movieCitySelect && movieCitySelect.value !== code) {
      const hasOpt = Array.from(movieCitySelect.options || []).some((o) => o.value === code);
      if (hasOpt) {
        movieCitySelect.value = code;
        movieCitySelect.dispatchEvent(new Event("change", { bubbles: true }));
      }
    }
    const movieCityChip = document.querySelector(`[data-city-filter="${code}"]`);
    if (movieCityChip && movieCityChip.getAttribute("aria-pressed") !== "true") {
      movieCityChip.click();
    }
  }

  async function persistCityToServer(city) {
    try {
      await fetch("/api/city", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ city }),
      });
    } catch (e) {}
  }

  /* Sinkronisasi awal saat halaman dimuat */
  syncCityUI(readSavedCity());

  /* Saat user membuka modal Lokasi Kamu, pastikan pilihan aktif tersinkron */
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-open-location-sheet]")) {
      syncCityUI(readSavedCity());
    }
  });

  /* Tutup modal Lokasi Kamu dengan tombol Escape */
  document.addEventListener("keydown", (event) => {
    const locModal = document.getElementById("location-sheet-modal");
    if (event.key === "Escape" && locModal && !locModal.hidden) {
      locModal.hidden = true;
    }
  });

  /* Dengarkan event dari auth_modal.js saat user menekan "Tetapkan Lokasi Ini" */
  window.addEventListener("titiket:citychange", (event) => {
    const nextCity = normalizeCity(event && event.detail ? event.detail.city : readSavedCity());
    if (document.body && document.body.dataset) {
      document.body.dataset.userCity = nextCity;
    }
    syncCityUI(nextCity);
    persistCityToServer(nextCity);
  });
})();
