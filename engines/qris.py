"""
EMVCo Merchant-Presented Mode (MPM) QRIS parser, validator, and Static-to-Dynamic converter.

Zero external dependencies — strict TLV parsing (never relies on fragile substring
splits like ``split("5802ID")``) with full CRC-16/CCITT-FALSE verification, acquirer
identification, optional convenience fee handling (Tags 55/56/57), and optional
Additional Data (Tag 62) reference/bill labels.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Mapping


# Default static QRIS payload decoded from the merchant's official GoPay Merchant QRIS.
# Override in production via env ``QRIS_STATIC_PAYLOAD`` or Flask config ``QRIS_STATIC_PAYLOAD``.
DEFAULT_STATIC_QRIS = (
    "00020101021126610014COM.GO-JEK.WWW01189360091431206554670210G120655467"
    "0303UMI51440014ID.CO.QRIS.WWW0215ID10264920132180303UMI520489995303360"
    "5802ID5924NARARYA AHSAN RAJOINTAN,6007TANGSEL61051541762140703A011103521"
    "630467A3"
)

_TAG_NAMES: dict[str, str] = {
    "00": "Payload Format Indicator",
    "01": "Point of Initiation Method",
    "26": "Merchant Account Info (Acquirer 26)",
    "27": "Merchant Account Info (Acquirer 27)",
    "51": "Merchant Account Info (QRIS National)",
    "52": "Merchant Category Code (MCC)",
    "53": "Transaction Currency",
    "54": "Transaction Amount",
    "55": "Tip / Convenience Fee Indicator",
    "56": "Convenience Fee (Fixed)",
    "57": "Convenience Fee (Percentage)",
    "58": "Country Code",
    "59": "Merchant Name",
    "60": "Merchant City",
    "61": "Postal Code",
    "62": "Additional Data Field Template",
    "63": "CRC-16/CCITT-FALSE",
    "64": "Merchant Information (Language Template)",
}

_ACQUIRER_BY_DOMAIN: dict[str, str] = {
    "COM.GO-JEK.WWW": "GoPay (Gojek)",
    "ID.CO.SHOPEE.WWW": "ShopeePay",
    "ID.DANA.WWW": "DANA",
    "ID.CO.OVO.WWW": "OVO",
    "ID.LINKAJA.WWW": "LinkAja",
    "ID.CO.BCA.WWW": "BCA",
    "ID.CO.BANKMANDIRI.WWW": "Bank Mandiri",
    "ID.CO.BRI.WWW": "BRI",
    "ID.CO.BNI.WWW": "BNI",
    "COM.NOBUBANK.WWW": "Nobu Bank",
    "ID.CO.CIMBNIAGA.WWW": "CIMB Niaga",
    "ID.CO.PERMATABANK.WWW": "PermataBank",
    "ID.CO.BANKBSI.WWW": "BSI",
    "COM.MIDTRANS.WWW": "Midtrans",
    "CO.XENDIT.WWW": "Xendit",
    "COM.DOKU.WWW": "DOKU",
    "ID.CO.PAYLABS.WWW": "Paylabs",
    "ID.CO.PJSP.WWW": "QRIS PJSP",
    "COM.TELKOM.WWW": "Finpay / Telkom",
    "ID.CO.OTTOPAY.WWW": "OttoPay",
    "ID.CO.BTN.WWW": "BTN",
    "ID.CO.DANAMON.WWW": "Bank Danamon",
    "ID.CO.SEABANK.WWW": "SeaBank",
    "ID.JAGO.WWW": "Bank Jago",
}

_ACQUIRER_BY_NNS: dict[str, str] = {
    "93600002": "BRI",
    "93600008": "Bank Mandiri",
    "93600009": "BNI",
    "93600011": "Bank Danamon",
    "93600013": "PermataBank",
    "93600014": "BCA",
    "93600022": "CIMB Niaga",
    "93600200": "BTN",
    "93600451": "BSI",
    "93600503": "Nobu Bank",
    "93600535": "SeaBank",
    "93600542": "Bank Jago",
    "93600811": "OttoPay",
    "93600814": "Midtrans",
    "93600815": "DOKU",
    "93600911": "LinkAja",
    "93600912": "OVO",
    "93600914": "GoPay (Gojek)",
    "93600915": "DANA",
    "93600918": "ShopeePay",
}

_CRITERIA_LABELS: dict[str, str] = {
    "UMI": "Usaha Mikro (UMI)",
    "UKE": "Usaha Kecil (UKE)",
    "UME": "Usaha Menengah (UME)",
    "UBE": "Usaha Besar (UBE)",
    "URE": "Reguler (URE)",
    "PSO": "Public Service Obligation (PSO)",
}

_SUBTAG_62_NAMES: dict[str, str] = {
    "01": "Bill Number",
    "02": "Mobile Number",
    "03": "Store Label",
    "04": "Loyalty Number",
    "05": "Reference Label",
    "06": "Customer Label",
    "07": "Terminal Label",
    "08": "Purpose of Transaction",
    "09": "Additional Consumer Data",
}

_IMAGE_MAGIC = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"RIFF",
)


class QrisError(ValueError):
    """Raised when a QRIS payload or conversion parameter is invalid."""


@dataclass(frozen=True)
class QrisData:
    """Structured view of a parsed EMVCo MPM QRIS payload."""

    raw: str
    payload_format: str
    initiation_method: str
    merchant_name: str
    merchant_city: str
    country_code: str
    currency: str
    mcc: str
    postal_code: str = ""
    amount: str | None = None
    tip_indicator: str | None = None
    fee_fixed: str | None = None
    fee_percent: str | None = None
    nmid: str = ""
    merchant_id: str = ""
    mpan: str = ""
    merchant_criteria: str = ""
    acquirer_domain: str = ""
    acquirer_name: str = ""
    terminal_label: str = ""
    reference_label: str = ""
    bill_number: str = ""
    crc: str = ""
    crc_valid: bool = False
    tags: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_dynamic(self) -> bool:
        return self.initiation_method == "12"

    @property
    def mode_label(self) -> str:
        return "Dinamis" if self.is_dynamic else "Statis"

    @property
    def criteria_label(self) -> str:
        return _CRITERIA_LABELS.get(self.merchant_criteria, self.merchant_criteria)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "payload_format": self.payload_format,
            "initiation_method": self.initiation_method,
            "is_dynamic": self.is_dynamic,
            "mode_label": self.mode_label,
            "merchant_name": self.merchant_name,
            "merchant_city": self.merchant_city,
            "postal_code": self.postal_code,
            "country_code": self.country_code,
            "currency": self.currency,
            "mcc": self.mcc,
            "amount": self.amount,
            "tip_indicator": self.tip_indicator,
            "fee_fixed": self.fee_fixed,
            "fee_percent": self.fee_percent,
            "nmid": self.nmid,
            "merchant_id": self.merchant_id,
            "mpan": self.mpan,
            "merchant_criteria": self.merchant_criteria,
            "criteria_label": self.criteria_label,
            "acquirer_domain": self.acquirer_domain,
            "acquirer_name": self.acquirer_name,
            "terminal_label": self.terminal_label,
            "reference_label": self.reference_label,
            "bill_number": self.bill_number,
            "crc": self.crc,
            "crc_valid": self.crc_valid,
            "tags": self.tags,
        }


def get_configured_static_qris(app_config: Mapping[str, Any] | None = None) -> str:
    """Return configured merchant static QRIS payload (env/config override or default)."""
    if app_config and app_config.get("QRIS_STATIC_PAYLOAD"):
        return str(app_config["QRIS_STATIC_PAYLOAD"]).strip()
    env_val = os.environ.get("QRIS_STATIC_PAYLOAD", "").strip()
    return env_val or DEFAULT_STATIC_QRIS


def crc16_ccitt(payload: str) -> str:
    """Compute EMVCo CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, xorout 0x0000)."""
    crc = 0xFFFF
    for byte in payload.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def verify_crc(payload: str) -> bool:
    """Verify the trailing EMVCo Tag 63 CRC-16/CCITT-FALSE checksum."""
    cleaned = (payload or "").strip()
    if len(cleaned) < 12 or cleaned[-8:-4] != "6304":
        return False
    expected = cleaned[-4:].upper()
    if not re.fullmatch(r"[0-9A-F]{4}", expected):
        return False
    return crc16_ccitt(cleaned[:-4]) == expected


def encode_tlv(tag: str, value: str) -> str:
    """Encode a single EMVCo Tag-Length-Value object."""
    if not re.fullmatch(r"\d{2}", tag):
        raise QrisError(f"Tag EMVCo tidak valid: {tag!r}")
    if len(value) > 99:
        raise QrisError(f"Panjang nilai tag {tag} melebihi 99 karakter.")
    return f"{tag}{len(value):02d}{value}"


def parse_tlv(data: str) -> list[tuple[str, str]]:
    """Parse an EMVCo TLV string into an ordered list of ``(tag, value)`` pairs."""
    if not isinstance(data, str) or not data:
        raise QrisError("Payload QRIS kosong.")
    items: list[tuple[str, str]] = []
    pos = 0
    total = len(data)
    while pos < total:
        if pos + 4 > total:
            raise QrisError(f"Header TLV terpotong pada posisi {pos}.")
        tag = data[pos : pos + 2]
        length_str = data[pos + 2 : pos + 4]
        if not tag.isdigit() or not length_str.isdigit():
            raise QrisError(f"Header TLV tidak valid pada posisi {pos}: {data[pos:pos + 4]!r}.")
        length = int(length_str)
        val_start = pos + 4
        val_end = val_start + length
        if val_end > total:
            raise QrisError(
                f"Nilai tag {tag} terpotong (butuh {length} karakter, tersisa {total - val_start})."
            )
        items.append((tag, data[val_start:val_end]))
        pos = val_end
    return items


def _resolve_acquirer_name(domain: str, mpan: str) -> str:
    dom_key = domain.strip().upper()
    if dom_key in _ACQUIRER_BY_DOMAIN:
        return _ACQUIRER_BY_DOMAIN[dom_key]
    if mpan and len(mpan) >= 8:
        nns = mpan[:8]
        if nns in _ACQUIRER_BY_NNS:
            return _ACQUIRER_BY_NNS[nns]
    return domain or "QRIS Acquirer"


def _tag_label(tag: str) -> str:
    if tag in _TAG_NAMES:
        return _TAG_NAMES[tag]
    num = int(tag)
    if 26 <= num <= 45:
        return f"Merchant Account Info (Tag {tag})"
    if 46 <= num <= 50:
        return f"Reserved Merchant Account (Tag {tag})"
    return f"EMVCo Tag {tag}"


def parse_qris(payload: str, *, strict_crc: bool = True) -> QrisData:
    """Parse and validate an EMVCo MPM QRIS string into structured metadata."""
    cleaned = (payload or "").strip()
    if not cleaned:
        raise QrisError("Payload QRIS tidak boleh kosong.")
    if "\n" in cleaned or "\r" in cleaned:
        cleaned = re.sub(r"[\r\n]+", "", cleaned)

    tlvs = parse_tlv(cleaned)
    if not tlvs or tlvs[0][0] != "00":
        raise QrisError("Payload bukan format EMVCo QRIS (harus diawali tag 00).")
    if tlvs[-1][0] != "63" or len(tlvs[-1][1]) != 4:
        raise QrisError("Payload QRIS tidak memiliki tag checksum 63 yang valid di akhir.")

    crc_valid = verify_crc(cleaned)
    if strict_crc and not crc_valid:
        raise QrisError(
            f"Checksum CRC16 QRIS tidak cocok (tertulis {tlvs[-1][1]}, seharusnya {crc16_ccitt(cleaned[:-4])})."
        )

    tag_map: dict[str, str] = {}
    tag_details: list[dict[str, Any]] = []
    acquirer_domain = ""
    mpan = ""
    merchant_id = ""
    nmid = ""
    merchant_criteria = ""
    terminal_label = ""
    reference_label = ""
    bill_number = ""

    for tag, value in tlvs:
        tag_map[tag] = value
        tag_num = int(tag)
        entry: dict[str, Any] = {
            "tag": tag,
            "name": _tag_label(tag),
            "length": len(value),
            "value": value,
        }

        if 26 <= tag_num <= 51:
            try:
                subtags = parse_tlv(value)
                sub_map = dict(subtags)
                entry["subtags"] = [
                    {"tag": st, "length": len(sv), "value": sv} for st, sv in subtags
                ]
                dom = sub_map.get("00", "")
                if tag == "51" or dom.upper() == "ID.CO.QRIS.WWW":
                    nmid = nmid or sub_map.get("02", "")
                    merchant_criteria = merchant_criteria or sub_map.get("03", "")
                elif not acquirer_domain:
                    acquirer_domain = dom
                    mpan = sub_map.get("01", "")
                    merchant_id = sub_map.get("02", "")
                    merchant_criteria = merchant_criteria or sub_map.get("03", "")
            except QrisError:
                pass
        elif tag == "62":
            try:
                subtags = parse_tlv(value)
                sub_map = dict(subtags)
                entry["subtags"] = [
                    {
                        "tag": st,
                        "name": _SUBTAG_62_NAMES.get(st, f"Subtag {st}"),
                        "length": len(sv),
                        "value": sv,
                    }
                    for st, sv in subtags
                ]
                bill_number = sub_map.get("01", "")
                reference_label = sub_map.get("05", "")
                terminal_label = sub_map.get("07", "")
            except QrisError:
                pass

        tag_details.append(entry)

    payload_format = tag_map.get("00", "")
    if payload_format != "01":
        raise QrisError(f"Payload Format Indicator tidak didukung: {payload_format!r} (harus '01').")

    initiation = tag_map.get("01", "")
    if initiation not in ("11", "12"):
        raise QrisError(
            f"Point of Initiation Method (tag 01) tidak valid: {initiation!r} (harus '11' atau '12')."
        )

    if "53" not in tag_map or "58" not in tag_map or "59" not in tag_map:
        raise QrisError("Payload QRIS tidak lengkap (tag wajib 53, 58, atau 59 hilang).")

    return QrisData(
        raw=cleaned,
        payload_format=payload_format,
        initiation_method=initiation,
        merchant_name=tag_map.get("59", ""),
        merchant_city=tag_map.get("60", ""),
        postal_code=tag_map.get("61", ""),
        country_code=tag_map.get("58", ""),
        currency=tag_map.get("53", ""),
        mcc=tag_map.get("52", ""),
        amount=tag_map.get("54"),
        tip_indicator=tag_map.get("55"),
        fee_fixed=tag_map.get("56"),
        fee_percent=tag_map.get("57"),
        nmid=nmid or merchant_id,
        merchant_id=merchant_id,
        mpan=mpan,
        merchant_criteria=merchant_criteria,
        acquirer_domain=acquirer_domain,
        acquirer_name=_resolve_acquirer_name(acquirer_domain, mpan),
        terminal_label=terminal_label,
        reference_label=reference_label,
        bill_number=bill_number,
        crc=tlvs[-1][1].upper(),
        crc_valid=crc_valid,
        tags=tag_details,
    )


def _format_emv_number(raw: int | float | Decimal | str, *, label: str, max_len: int = 13) -> str:
    """Format a positive numeric amount/fee according to EMVCo rules (digits + optional dot)."""
    if isinstance(raw, bool):
        raise QrisError(f"{label} harus berupa angka positif.")
    text = str(raw).strip().replace(" ", "")
    if not text:
        raise QrisError(f"{label} tidak boleh kosong.")
    # Allow Indonesian thousands separators only if unambiguous? No — stay strict to avoid 10.500 vs 10.5 bugs.
    if "," in text:
        raise QrisError(f"{label} tidak boleh mengandung koma (gunakan titik untuk desimal).")
    try:
        dec = Decimal(text)
    except InvalidOperation as exc:
        raise QrisError(f"{label} bukan angka yang valid: {raw!r}.") from exc
    if not dec.is_finite() or dec <= 0:
        raise QrisError(f"{label} harus lebih besar dari 0.")

    # Normalize without scientific notation and drop trailing ".00" for integer Rupiah
    normalized = format(dec.normalize(), "f")
    if "." in normalized:
        whole, frac = normalized.split(".", 1)
        frac = frac.rstrip("0")
        if len(frac) > 2:
            raise QrisError(f"{label} maksimal memiliki 2 angka di belakang koma.")
        formatted = f"{whole}.{frac}" if frac else whole
    else:
        formatted = normalized

    if len(formatted) > max_len:
        raise QrisError(f"{label} terlalu panjang (maksimal {max_len} karakter).")
    return formatted


def _sanitize_subtag_text(value: str, *, label: str, max_len: int = 25) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9 ._\-/]", "", value.strip())
    if not cleaned:
        raise QrisError(f"{label} tidak valid (gunakan karakter alfanumerik).")
    return cleaned[:max_len]


def _update_additional_data(
    existing_value: str | None,
    *,
    bill_number: str | None = None,
    reference_label: str | None = None,
) -> str:
    subtags = parse_tlv(existing_value) if existing_value else []
    updates: dict[str, str] = {}
    if bill_number is not None and str(bill_number).strip():
        updates["01"] = _sanitize_subtag_text(str(bill_number), label="Nomor tagihan")
    if reference_label is not None and str(reference_label).strip():
        updates["05"] = _sanitize_subtag_text(str(reference_label), label="Label referensi")

    # Preserve existing subtags in place while replacing/inserting updated ones in numeric order.
    merged: dict[str, str] = {tag: val for tag, val in subtags}
    merged.update(updates)
    ordered_tags = sorted(merged.keys(), key=lambda t: int(t))
    return "".join(encode_tlv(t, merged[t]) for t in ordered_tags)


def static_to_dynamic(
    static_qris: str,
    amount: int | float | Decimal | str,
    *,
    fee_type: str | None = None,
    fee_value: int | float | Decimal | str | None = None,
    reference_label: str | None = None,
    bill_number: str | None = None,
) -> str:
    """
    Convert a valid Static (or Dynamic) EMVCo QRIS payload into a Dynamic QRIS
    with exact transaction amount (Tag 54), optional convenience fee (Tags 55/56/57),
    optional Additional Data reference/bill tags (Tag 62), and fresh CRC-16/CCITT-FALSE.
    """
    parsed = parse_qris(static_qris, strict_crc=True)
    amount_str = _format_emv_number(amount, label="Nominal transaksi", max_len=13)

    # Validate optional convenience fee / tip indicator per EMVCo MPM spec.
    fee_mode = (fee_type or "").strip().lower()
    fee_tags: list[tuple[str, str]] = []
    if fee_mode in ("", "none"):
        pass
    elif fee_mode in ("fixed", "rupiah", "flat"):
        if fee_value is None or str(fee_value).strip() == "":
            raise QrisError("Nilai biaya layanan tetap (Rupiah) wajib diisi.")
        fixed_str = _format_emv_number(fee_value, label="Biaya layanan tetap", max_len=13)
        fee_tags = [("55", "02"), ("56", fixed_str)]
    elif fee_mode in ("percent", "percentage", "persen"):
        if fee_value is None or str(fee_value).strip() == "":
            raise QrisError("Nilai persentase biaya layanan wajib diisi.")
        pct_str = _format_emv_number(fee_value, label="Biaya layanan persentase", max_len=5)
        if Decimal(pct_str) >= Decimal("100"):
            raise QrisError("Persentase biaya layanan harus kurang dari 100%.")
        fee_tags = [("55", "03"), ("57", pct_str)]
    elif fee_mode == "tip":
        fee_tags = [("55", "01")]
    else:
        raise QrisError(f"Tipe biaya tidak dikenal: {fee_type!r} (pilih none, fixed, percent, atau tip).")

    original_tlvs = parse_tlv(parsed.raw)

    # Rebuild TLV list cleanly without duplicating tags 54/55/56/57/63.
    rebuilt: list[tuple[str, str]] = []
    inserted_amount_block = False
    has_tag_62 = False
    want_tag_62_update = bool(
        (reference_label and str(reference_label).strip())
        or (bill_number and str(bill_number).strip())
    )

    for tag, value in original_tlvs:
        if tag in ("54", "55", "56", "57", "63"):
            continue
        if tag == "01":
            rebuilt.append(("01", "12"))
            continue

        # Place Tag 54 (+ optional 55/56/57) in canonical EMVCo position (right before Tag 58).
        if not inserted_amount_block and int(tag) >= 58:
            rebuilt.append(("54", amount_str))
            rebuilt.extend(fee_tags)
            inserted_amount_block = True

        if tag == "62":
            has_tag_62 = True
            if want_tag_62_update:
                updated_62 = _update_additional_data(
                    value,
                    bill_number=bill_number,
                    reference_label=reference_label,
                )
                rebuilt.append(("62", updated_62))
            else:
                rebuilt.append(("62", value))
            continue

        rebuilt.append((tag, value))

    if not inserted_amount_block:
        rebuilt.append(("54", amount_str))
        rebuilt.extend(fee_tags)

    if want_tag_62_update and not has_tag_62:
        rebuilt.append(
            (
                "62",
                _update_additional_data(
                    None,
                    bill_number=bill_number,
                    reference_label=reference_label,
                ),
            )
        )

    body = "".join(encode_tlv(t, v) for t, v in rebuilt) + "6304"
    crc = crc16_ccitt(body)
    result = body + crc
    if not verify_crc(result):  # pragma: no cover - invariant guard
        raise QrisError("Gagal memverifikasi CRC16 pada QRIS dinamis hasil konversi.")
    return result


def decode_qris_image(image_bytes: bytes) -> str:
    """
    Decode a QRIS payload string from an uploaded image (PNG/JPG/GIF/WebP) using ``zbarimg``.

    Raises ``QrisError`` if the image is invalid, exceeds size bounds, ``zbarimg`` is
    unavailable, or no valid EMVCo QRIS code is detected.
    """
    if not image_bytes:
        raise QrisError("Berkas gambar QRIS kosong.")
    if len(image_bytes) > 4 * 1024 * 1024:
        raise QrisError("Ukuran gambar terlalu besar (maksimal 4 MB).")
    if not any(image_bytes.startswith(sig) for sig in _IMAGE_MAGIC):
        raise QrisError("Format gambar tidak didukung (gunakan PNG, JPG, GIF, atau WebP).")

    zbar = shutil.which("zbarimg")
    if not zbar:
        raise QrisError(
            "Pemindai gambar (zbarimg) belum terpasang di server. Tempelkan string QRIS secara langsung."
        )

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".img", delete=False) as tmp:
            tmp.write(image_bytes)
            tmp_path = tmp.name
        proc = subprocess.run(
            [zbar, "--quiet", "--raw", "--nodbus", "-Sdisable", "-Sqrcode.enable", tmp_path],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise QrisError("Pemindaian gambar QRIS melebihi batas waktu.") from exc
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        raise QrisError("Tidak ditemukan kode QR yang terbaca pada gambar ini.")

    # Prefer the first decoded QR string that validates as an EMVCo QRIS payload.
    for candidate in lines:
        try:
            parse_qris(candidate, strict_crc=True)
            return candidate
        except QrisError:
            continue
    raise QrisError("Kode QR terbaca, tetapi bukan format EMVCo QRIS yang valid.")
