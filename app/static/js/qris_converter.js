// qris_converter.js: interaktivitas Konverter QRIS Statis ke Dinamis (/qris).
(function () {
  var form = document.getElementById('qris-converter-form');
  if (!form) return;

  var staticInput = document.getElementById('qris-static-input');
  var amountInput = document.getElementById('qris-amount-input');
  var feeTypeSelect = document.getElementById('qris-fee-type');
  var feeValueWrap = document.getElementById('qris-fee-value-wrap');
  var feeValueLabel = document.getElementById('qris-fee-value-label');
  var feeValueInput = document.getElementById('qris-fee-value');
  var refInput = document.getElementById('qris-ref-input');
  var billInput = document.getElementById('qris-bill-input');
  var errorBox = document.getElementById('qris-error-box');
  var sourceStatus = document.getElementById('qris-source-status');
  var crcBadge = document.getElementById('qris-crc-badge');
  var svgHost = document.getElementById('qris-svg-host');
  var outMerchant = document.getElementById('qris-out-merchant');
  var outNmid = document.getElementById('qris-out-nmid');
  var outLocation = document.getElementById('qris-out-location');
  var outAmount = document.getElementById('qris-out-amount');
  var dynamicOut = document.getElementById('qris-dynamic-output');
  var tlvBody = document.getElementById('qris-tlv-body');
  var tlvCount = document.getElementById('qris-tlv-count');
  var copyBtn = document.getElementById('qris-copy-btn');
  var dlPngBtn = document.getElementById('qris-dl-png');
  var dlSvgBtn = document.getElementById('qris-dl-svg');
  var resetBtn = document.getElementById('qris-reset-default');
  var uploadZone = document.getElementById('qris-upload-zone');
  var uploadInput = document.getElementById('qris-image-input');
  var uploadBtn = document.getElementById('qris-upload-btn');

  var DYNAMIC_TAGS = { '01': true, '54': true, '55': true, '56': true, '57': true, '63': true };

  function formatRupiah(val) {
    var num = Number(val);
    if (!Number.isFinite(num)) return 'Rp ' + String(val || '0');
    return 'Rp ' + num.toLocaleString('id-ID');
  }

  function showError(msg) {
    if (!errorBox) return;
    if (!msg) {
      errorBox.hidden = true;
      errorBox.textContent = '';
      return;
    }
    errorBox.textContent = msg;
    errorBox.hidden = false;
  }

  function syncFeeField() {
    if (!feeTypeSelect || !feeValueWrap) return;
    var mode = feeTypeSelect.value;
    var needsValue = mode === 'fixed' || mode === 'percent';
    feeValueWrap.hidden = !needsValue;
    if (feeValueInput) feeValueInput.required = needsValue;
    if (feeValueLabel) {
      feeValueLabel.textContent = mode === 'percent' ? 'Persentase Biaya (%)' : 'Biaya Layanan (Rp)';
    }
    if (feeValueInput) {
      feeValueInput.placeholder = mode === 'percent' ? 'Contoh: 0.7' : 'Contoh: 2500';
    }
  }

  function renderSvgSafely(svgText) {
    if (!svgHost || !svgText) return;
    var img = document.createElement('img');
    img.width = 240;
    img.height = 240;
    img.alt = 'Kode QR QRIS Dinamis siap pindai';
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgText);
    svgHost.textContent = '';
    svgHost.appendChild(img);
  }

  function renderTlvTable(tags) {
    if (!tlvBody) return;
    tlvBody.textContent = '';
    (tags || []).forEach(function (t) {
      var tr = document.createElement('tr');
      if (DYNAMIC_TAGS[t.tag]) tr.className = 'is-dynamic-tag';

      var tdTag = document.createElement('td');
      tdTag.className = 'num';
      var codeTag = document.createElement('code');
      codeTag.textContent = t.tag;
      tdTag.appendChild(codeTag);

      var tdName = document.createElement('td');
      tdName.textContent = t.name || '';

      var tdLen = document.createElement('td');
      tdLen.className = 'num';
      tdLen.textContent = String(t.length).padStart(2, '0');

      var tdVal = document.createElement('td');
      tdVal.className = 'qris-tlv-val num';
      var codeVal = document.createElement('code');
      codeVal.textContent = t.value || '';
      tdVal.appendChild(codeVal);

      tr.appendChild(tdTag);
      tr.appendChild(tdName);
      tr.appendChild(tdLen);
      tr.appendChild(tdVal);
      tlvBody.appendChild(tr);
    });
    if (tlvCount) tlvCount.textContent = String((tags || []).length) + ' tag terbaca';
  }

  async function runConvert() {
    showError('');
    var body = {
      static_qris: staticInput ? staticInput.value.trim() : '',
      amount: amountInput ? amountInput.value.trim() : '',
      fee_type: feeTypeSelect ? feeTypeSelect.value : 'none',
      fee_value: feeValueInput ? feeValueInput.value.trim() : '',
      reference_label: refInput ? refInput.value.trim() : '',
      bill_number: billInput ? billInput.value.trim() : ''
    };
    try {
      var res = await fetch('/qris/api/convert', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(body)
      });
      var data = await res.json();
      if (!res.ok || !data.ok) {
        if (sourceStatus) {
          sourceStatus.textContent = 'Periksa Input';
          sourceStatus.classList.add('is-error');
        }
        showError(data.error || 'Gagal mengonversi QRIS.');
        return;
      }
      if (sourceStatus) {
        sourceStatus.textContent = 'CRC16 Valid';
        sourceStatus.classList.remove('is-error');
      }
      var parsed = data.parsed || {};
      renderSvgSafely(data.svg);
      if (dynamicOut) dynamicOut.value = data.dynamic_qris || '';
      if (crcBadge) crcBadge.textContent = 'CRC ' + (parsed.crc || '') + ' · Valid';
      if (outMerchant) outMerchant.textContent = parsed.merchant_name || 'Merchant QRIS';
      if (outNmid) outNmid.textContent = parsed.nmid ? ('NMID: ' + parsed.nmid) : '';
      if (outLocation) {
        var bits = [parsed.merchant_city, parsed.acquirer_name].filter(Boolean);
        var crit = parsed.merchant_criteria ? (' (' + parsed.merchant_criteria + ')') : '';
        outLocation.textContent = bits.join(' · ') + crit;
      }
      if (outAmount) outAmount.textContent = formatRupiah(parsed.amount);
      renderTlvTable(parsed.tags || []);
    } catch (err) {
      showError('Gagal terhubung ke server konverter QRIS.');
    }
  }

  async function decodeUploadedFile(file) {
    if (!file) return;
    showError('');
    var fd = new FormData();
    fd.append('image', file);
    try {
      var res = await fetch('/qris/api/decode-image', {
        method: 'POST',
        body: fd
      });
      var data = await res.json();
      if (!res.ok || !data.ok) {
        showError(data.error || 'Gambar QRIS gagal dipindai.');
        return;
      }
      if (staticInput) staticInput.value = data.payload || '';
      if (sourceStatus) {
        sourceStatus.textContent = 'Dipindai · CRC16 Valid';
        sourceStatus.classList.remove('is-error');
      }
      await runConvert();
    } catch (err) {
      showError('Gagal mengunggah gambar QRIS.');
    }
  }

  async function downloadFile(fmt) {
    var payload = dynamicOut ? dynamicOut.value.trim() : '';
    if (!payload) return;
    try {
      var res = await fetch('/qris/api/download.' + fmt, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ payload: payload })
      });
      if (!res.ok) {
        var errJson = await res.json().catch(function () { return {}; });
        showError(errJson.error || 'Gagal mengunduh QRIS.');
        return;
      }
      var blob = await res.blob();
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'QRIS-dinamis.' + fmt;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    } catch (err) {
      showError('Gagal mengunduh berkas QRIS.');
    }
  }

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    runConvert();
  });

  if (feeTypeSelect) {
    feeTypeSelect.addEventListener('change', syncFeeField);
    syncFeeField();
  }

  document.querySelectorAll('[data-qris-preset]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      if (amountInput) amountInput.value = btn.getAttribute('data-qris-preset') || '50000';
      runConvert();
    });
  });

  if (resetBtn) {
    resetBtn.addEventListener('click', function () {
      if (staticInput) staticInput.value = resetBtn.getAttribute('data-default-qris') || '';
      if (feeTypeSelect) feeTypeSelect.value = 'none';
      if (feeValueInput) feeValueInput.value = '';
      if (refInput) refInput.value = '';
      if (billInput) billInput.value = '';
      syncFeeField();
      runConvert();
    });
  }

  if (copyBtn && dynamicOut) {
    copyBtn.addEventListener('click', function () {
      var text = dynamicOut.value.trim();
      if (!text) return;
      var done = function () {
        copyBtn.textContent = 'String Tersalin ✓';
        window.setTimeout(function () { copyBtn.textContent = 'Salin String Dinamis'; }, 2000);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, done);
      } else {
        dynamicOut.select();
        done();
      }
    });
  }

  if (dlPngBtn) dlPngBtn.addEventListener('click', function () { downloadFile('png'); });
  if (dlSvgBtn) dlSvgBtn.addEventListener('click', function () { downloadFile('svg'); });

  if (uploadBtn && uploadInput) {
    uploadBtn.addEventListener('click', function () { uploadInput.click(); });
    uploadInput.addEventListener('change', function () {
      if (uploadInput.files && uploadInput.files[0]) {
        decodeUploadedFile(uploadInput.files[0]);
        uploadInput.value = '';
      }
    });
  }

  if (uploadZone) {
    ['dragenter', 'dragover'].forEach(function (ev) {
      uploadZone.addEventListener(ev, function (e) {
        e.preventDefault();
        uploadZone.classList.add('is-dragover');
      });
    });
    ['dragleave', 'drop'].forEach(function (ev) {
      uploadZone.addEventListener(ev, function (e) {
        e.preventDefault();
        uploadZone.classList.remove('is-dragover');
      });
    });
    uploadZone.addEventListener('drop', function (e) {
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
        decodeUploadedFile(e.dataTransfer.files[0]);
      }
    });
  }
})();
