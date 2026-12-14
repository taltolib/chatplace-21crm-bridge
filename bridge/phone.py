"""Telefon raqamini O'zbekiston formatiga keltirish va tekshirish.

Mijoz raqamni qanday yozsa ham (bo'shliq, chiziqcha, qavs, 0/8/00 prefiks, +998 takror,
matn ichida, boshqa yozuvdagi raqamlar) — iloji bo'lsa '+998XXXXXXXXX' ga keltiriladi.
"""
import re
import unicodedata
from typing import Any, List, Optional

# Matn ichidan raqamga o'xshash bo'laklarni ajratish: raqamlar orasida bo'shliq, -, (, ), . bo'lishi mumkin
_CHUNK_RE = re.compile(r"\+?\d[\d\s\-().]{6,}\d")


def _ascii_digits(s: str) -> str:
    """Har qanday yozuvdagi raqamlarni (masalan, ٠١٢ yoki ０１２) oddiy 0-9 ga aylantiradi."""
    out = []
    for ch in s:
        if ch.isdigit():
            try:
                out.append(str(unicodedata.digit(ch)))
                continue
            except (TypeError, ValueError):
                pass
        out.append(ch)
    return "".join(out)


def _national(digits: str) -> Optional[str]:
    """Faqat raqamlardan iborat qatordan 9 xonali milliy qismni topadi."""
    if digits.startswith("00"):            # 00998... xalqaro prefiks
        digits = digits[2:]
    while digits.startswith("998998"):     # +998 ikki marta yozilgan
        digits = digits[3:]
    if len(digits) == 13 and digits.startswith("9980"):   # +998 0 90 ...
        digits = "998" + digits[4:]

    if len(digits) == 12 and digits.startswith("998"):
        return digits[3:]
    if len(digits) == 9:
        return digits
    if len(digits) == 10 and digits[0] in "08":           # 0 90 123 45 67 yoki 8 90 123 45 67
        return digits[1:]
    if len(digits) == 11 and digits.startswith("27"):     # ChatPlace +27 xatosi
        return digits[2:]
    return None


def _valid(national: str) -> bool:
    # Operator/hudud kodi 0 bilan boshlanmaydi, hamma raqam bir xil bo'lmaydi (soxta raqam)
    return len(national) == 9 and national[0] != "0" and len(set(national)) > 1


def _international(digits: str, explicit: bool) -> Optional[str]:
    """Chet el raqami: '+' yoki '00' bilan yozilgan (explicit) yoki prefikssiz Rossiya/Qozog'iston raqami."""
    if digits.startswith("00"):
        digits, explicit = digits[2:], True
    if not explicit and len(digits) == 11 and digits[0] in "78" and digits[1] in "79":
        digits = "7" + digits[1:]                     # 8 912 ... / 7 912 ... -> +7 912 ...
    elif not explicit:
        return None
    if digits.startswith("998"):                     # O'zbekiston raqami, lekin uzunligi noto'g'ri
        return None
    # E.164: 15 raqamgacha; juda qisqa yoki bir xil raqamlardan iborat qatorlar soxta
    if 10 <= len(digits) <= 15 and digits[0] != "0" and len(set(digits)) > 2:
        return "+" + digits
    return None


def normalize_phone(raw: Any) -> Optional[str]:
    """O'zbekiston raqami '+998XXXXXXXXX', chet el raqami '+<davlat kodi><raqam>', aks holda None."""
    text = _ascii_digits(str(raw or ""))
    chunks = _CHUNK_RE.findall(text)
    candidates: List[str] = [re.sub(r"\D", "", text)]               # butun matndagi barcha raqamlar
    candidates += [re.sub(r"\D", "", m) for m in chunks]            # matn ichidagi alohida bo'laklar
    for digits in candidates:
        national = _national(digits)
        if national and _valid(national):
            return "+998" + national
    # O'zbekiston raqami topilmadi — chet el raqami bo'lishi mumkin
    for chunk in chunks:
        found = _international(re.sub(r"\D", "", chunk), chunk.lstrip().startswith("+"))
        if found:
            return found
    return None


def is_uzbek(phone: str) -> bool:
    return phone.startswith("+998")


def national_part(phone: str) -> str:
    """'+998901234567' -> '901234567' (CRM qidiruvi shu formatni kutadi)."""
    return re.sub(r"\D", "", phone)[-9:]


def mask_phone(phone: Any) -> str:
    """Log uchun: +998901234567 -> +9989******67."""
    s = str(phone or "")
    if len(s) <= 6:
        return "***"
    return s[:5] + "*" * (len(s) - 7) + s[-2:]
