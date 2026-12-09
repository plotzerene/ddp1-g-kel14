// profile.js: manajemen tab status pesanan, buku alamat pengiriman, hitung mundur, dan modal e-tiket.
(function () {
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[data-profile-tab]'));
  var eticketModal = document.getElementById('profile-eticket-modal');
  var eticketBody = document.getElementById('profile-eticket-body');
  var eticketClose = document.getElementById('profile-eticket-close');
  var qrisModal = document.getElementById('profile-qris-modal');
  var qrisClose = document.getElementById('profile-qris-close');
  var addressModal = document.getElementById('address-sheet-modal');
  var addressForm = document.getElementById('new-address-form');
  var addressError = document.getElementById('address-form-error');

  function showAddressError(msg, focusEl) {
    if (addressForm) {
      addressForm.querySelectorAll('[aria-invalid="true"]').forEach(function (el) {
        el.removeAttribute('aria-invalid');
      });
    }
    if (!addressError) return;
    if (!msg) {
      addressError.textContent = '';
      addressError.hidden = true;
      return;
    }
    addressError.textContent = msg;
    addressError.hidden = false;
    if (focusEl && typeof focusEl.focus === 'function') {
      focusEl.setAttribute('aria-invalid', 'true');
      focusEl.focus();
    }
    if (typeof addressError.scrollIntoView === 'function') {
      addressError.scrollIntoView({ block: 'nearest' });
    }
  }

  function activateTab(tabName) {
    tabs.forEach(function (tab) {
      var active = tab.getAttribute('data-profile-tab') === tabName;
      tab.setAttribute('aria-selected', String(active));
    });
    ['pending', 'completed', 'cancelled', 'addresses', 'account'].forEach(function (name) {
      var panel = document.getElementById('panel-' + name);
      if (panel) panel.hidden = name !== tabName;
    });
  }

  tabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      activateTab(tab.getAttribute('data-profile-tab'));
    });
  });

  var countdownNodes = Array.prototype.slice.call(document.querySelectorAll('[data-countdown-sec]'));
  if (countdownNodes.length > 0) {
    window.setInterval(function () {
      countdownNodes.forEach(function (el) {
        var sec = Math.max(0, Number(el.getAttribute('data-countdown-sec') || 0) - 1);
        el.setAttribute('data-countdown-sec', String(sec));
        var mm = String(Math.floor(sec / 60)).padStart(2, '0');
        var ss = String(sec % 60).padStart(2, '0');
        el.textContent = mm + ':' + ss;
      });
    }, 1000);
  }

  document.addEventListener('click', async function (event) {
    var qrisBtn = event.target.closest('[data-open-qris]');
    if (qrisBtn && qrisModal) {
      var qrisCode = qrisBtn.getAttribute('data-open-qris') || '';
      var qrisTotal = qrisBtn.getAttribute('data-qris-total') || '';
      var qrisMerchant = qrisBtn.getAttribute('data-qris-merchant') || 'Merchant QRIS';
      var qrisNmid = qrisBtn.getAttribute('data-qris-nmid') || '';
      var qrisPayload = qrisBtn.getAttribute('data-qris-payload') || '';
      var qrisSvgUrl = qrisBtn.getAttribute('data-qris-svg-url') || ('/checkout/qris/' + encodeURIComponent(qrisCode) + '.svg');
      var qrisPngUrl = qrisBtn.getAttribute('data-qris-png-url') || ('/checkout/qris/' + encodeURIComponent(qrisCode) + '.png?download=1');

      document.getElementById('profile-qris-code').textContent = qrisCode;
      document.getElementById('profile-qris-total').textContent = qrisTotal;
      var merchantEl = document.getElementById('profile-qris-merchant');
      if (merchantEl) merchantEl.textContent = qrisMerchant;
      var nmidEl = document.getElementById('profile-qris-nmid');
      if (nmidEl) nmidEl.textContent = qrisNmid ? ('NMID: ' + qrisNmid) : '';
      var imgEl = document.getElementById('profile-qris-img');
      if (imgEl) imgEl.src = qrisSvgUrl;
      var dlEl = document.getElementById('profile-qris-download');
      if (dlEl) dlEl.href = qrisPngUrl;
      var copyBtn = document.getElementById('profile-qris-copy');
      if (copyBtn) {
        copyBtn.setAttribute('data-qris-payload', qrisPayload);
        copyBtn.textContent = 'Salin Payload QRIS';
      }
      if (typeof qrisModal.showModal === 'function') qrisModal.showModal();
      else qrisModal.setAttribute('open', '');
      return;
    }

    var profileQrisCopy = event.target.closest('#profile-qris-copy');
    if (profileQrisCopy) {
      var payloadText = profileQrisCopy.getAttribute('data-qris-payload') || '';
      if (payloadText && navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(payloadText).then(function () {
          profileQrisCopy.textContent = 'Payload Tersalin ✓';
          window.setTimeout(function () {
            profileQrisCopy.textContent = 'Salin Payload QRIS';
          }, 2000);
        });
      }
      return;
    }
    var openBtn = event.target.closest('[data-open-eticket]');
    if (openBtn && eticketModal && eticketBody) {
      var code = openBtn.getAttribute('data-open-eticket');
      var tpl = document.getElementById('eticket-tpl-' + code);
      if (tpl) {
        eticketBody.innerHTML = '';
        eticketBody.appendChild(tpl.content.cloneNode(true));
        if (typeof eticketModal.showModal === 'function') eticketModal.showModal();
        else eticketModal.setAttribute('open', '');
      }
      return;
    }

    var cancelBtn = event.target.closest('[data-profile-cancel]');
    if (cancelBtn) {
      var orderCode = cancelBtn.getAttribute('data-profile-cancel');
      await fetch('/checkout/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({
          action: 'cancel_order',
          reason: 'Dibatalkan melalui halaman Pesanan Saya',
          order_code: orderCode
        })
      });
      window.location.href = '/profile?tab=cancelled';
      return;
    }

    if (event.target.closest('#open-address-sheet-btn') && addressModal) {
      showAddressError('');
      addressModal.hidden = false;
      return;
    }
    if (event.target.closest('[data-address-close]') && addressModal) {
      showAddressError('');
      addressModal.hidden = true;
      return;
    }

    var defBtn = event.target.closest('[data-set-default-addr]');
    if (defBtn) {
      await fetch('/checkout/api/addresses/default', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ address_id: defBtn.getAttribute('data-set-default-addr') })
      });
      window.location.href = '/profile?tab=addresses';
      return;
    }

    var delBtn = event.target.closest('[data-delete-addr]');
    if (delBtn) {
      var addrId = delBtn.getAttribute('data-delete-addr') || '';
      var addrLabel = delBtn.getAttribute('data-delete-addr-label') || 'alamat ini';
      if (!addrId || !window.confirm('Hapus "' + addrLabel + '" dari Buku Alamat Pengiriman?')) return;
      delBtn.disabled = true;
      try {
        var delRes = await fetch('/checkout/api/addresses/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ address_id: addrId })
        });
        if (delRes.ok) {
          window.location.href = '/profile?tab=addresses';
          return;
        }
      } catch (_) {}
      delBtn.disabled = false;
    }
  });

  if (addressForm) {
    addressForm.addEventListener('input', function () {
      showAddressError('');
    });

    addressForm.addEventListener('submit', async function (event) {
      event.preventDefault();
      showAddressError('');

      var streetInput = addressForm.querySelector('#addr-street');
      var cityInput = addressForm.querySelector('#addr-city');
      var submitBtn = addressForm.querySelector('button[type="submit"]');
      var fd = new FormData(addressForm);
      var streetVal = String(fd.get('street') || '').trim();
      var cityVal = String(fd.get('city') || '').trim();

      if (streetVal.length < 5) {
        showAddressError('Alamat lengkap minimal 5 karakter.', streetInput);
        return;
      }
      if (cityVal.length < 5) {
        showAddressError('Kota & kode pos minimal 5 karakter.', cityInput);
        return;
      }

      var origLabel = submitBtn ? submitBtn.textContent : '';
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = 'Menyimpan...';
      }

      var redirected = false;
      try {
        var res = await fetch('/checkout/api/addresses', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({
            tag: fd.get('tag'),
            label: fd.get('label'),
            recipient: fd.get('recipient'),
            phone: fd.get('phone'),
            street: streetVal,
            city: cityVal,
            make_default: Boolean(fd.get('make_default'))
          })
        });
        if (res.ok) {
          redirected = true;
          window.location.href = '/profile?tab=addresses';
          return;
        }
        var data = {};
        try { data = await res.json(); } catch (_) {}
        showAddressError(
          (data && (data.error || data.message)) || 'Gagal menyimpan alamat. Periksa kembali isian Anda.'
        );
      } catch (_) {
        showAddressError('Koneksi terputus. Coba simpan alamat lagi.');
      } finally {
        if (!redirected && submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = origLabel;
        }
      }
    });
  }

  if (qrisClose && qrisModal) {
    qrisClose.addEventListener('click', function () {
      if (typeof qrisModal.close === 'function') qrisModal.close();
      else qrisModal.removeAttribute('open');
    });
  }
  if (eticketClose && eticketModal) {
    eticketClose.addEventListener('click', function () {
      if (typeof eticketModal.close === 'function') eticketModal.close();
      else eticketModal.removeAttribute('open');
    });
  }
})();
