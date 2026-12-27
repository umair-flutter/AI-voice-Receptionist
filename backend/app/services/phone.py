import phonenumbers


def normalize_phone(raw: str | None, region: str = "US") -> str | None:
    """Return E.164 (+15551234567) or None if it is not a valid number."""
    if not raw:
        return None
    raw = str(raw).strip()
    try:
        parsed = phonenumbers.parse(raw, None if raw.startswith("+") else region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(parsed):
        return None
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def mask_phone(e164: str | None) -> str:
    if not e164:
        return "unknown"
    return f"***-***-{e164[-4:]}"


def speakable_phone(e164: str | None) -> str:
    """'+15551234567' -> '5 5 5, 1 2 3, 4 5 6 7' so TTS reads digits clearly."""
    if not e164:
        return ""
    digits = e164.lstrip("+")
    if digits.startswith("1") and len(digits) == 11:
        digits = digits[1:]
    if len(digits) == 10:
        groups = [digits[:3], digits[3:6], digits[6:]]
    else:
        groups = [digits[i : i + 3] for i in range(0, len(digits), 3)]
    return ", ".join(" ".join(g) for g in groups)
