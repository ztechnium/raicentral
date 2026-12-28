"""Deterministic detectors behind the guardrail templates.

Every detector is a pure function ``text -> [(start, end)]``. No network calls and no
model calls, so results are repeatable. Patterns use bounded quantifiers: guardrails
run on untrusted text and must not be a denial-of-service vector.

Detectors that work on *normalized* text (injection, safety phrases) cannot be mapped
back to the original offsets, so they can block or observe but never mask.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from functools import cached_property

Span = tuple[int, int]
Finder = Callable[[str], list[Span]]

# 1:1 replacement, so offsets stay valid for masking.
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ARABIC_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"})
_ARABIC_MARKS = re.compile("[\u064b-\u065f\u0670\u0640]")


@dataclass(frozen=True)
class Detector:
    key: str
    label: str
    find: Finder
    normalized: bool = False
    # Whether the LAST4 mask style may reveal the last four characters.
    partial_ok: bool = False

    @property
    def maskable(self) -> bool:
        return not self.normalized

    @property
    def placeholder(self) -> str:
        return f"[{self.key.upper()}]"


def fold_digits(text: str) -> str:
    return text.translate(_DIGITS)


def normalize_text(text: str) -> str:
    """Undo common evasions: look-alike forms, zero-width characters, Arabic marks."""
    if not text.isascii():  # plain ASCII has none of these
        text = unicodedata.normalize("NFKC", text)
        hidden = {ord(ch): None for ch in set(text) if unicodedata.category(ch) == "Cf"}
        text = text.translate(hidden)
        text = _ARABIC_MARKS.sub("", text).translate(_ARABIC_FOLD)
    return re.sub(r"\s+", " ", text).lower()


def _rx(
    pattern: str,
    *,
    flags: int = 0,
    group: int = 0,
    check: Callable[[str], bool] | None = None,
) -> Finder:
    compiled = re.compile(pattern, flags)

    def find(text: str) -> list[Span]:
        return [
            m.span(group)
            for m in compiled.finditer(text)
            if check is None or check(m.group(group))
        ]

    return find


def _any(*patterns: str) -> Finder:
    compiled = [re.compile(p) for p in patterns]

    def find(text: str) -> list[Span]:
        return [m.span() for p in compiled for m in p.finditer(text)]

    return find


def _near(
    context: str, value: str, *, check: Callable[[str], bool] | None = None
) -> Finder:
    """``value`` only when a context word appears shortly before it."""
    return _rx(
        rf"(?i:{context})[^\n]{{0,40}}?(?<![\w])({value})(?![\w])",
        group=1,
        check=check,
    )


# --- checksums --------------------------------------------------------------


def _only_digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def luhn_ok(value: str) -> bool:
    digits = [int(c) for c in _only_digits(value)]
    if len(digits) < 10 or len(set(digits)) == 1:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


_IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22,
    "BH": 22, "BR": 29, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18,
    "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22,
    "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22,
    "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28,
    "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19,
    "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15, "PK": 24, "PL": 28, "PS": 29,
    "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SE": 24, "SI": 19, "SK": 24,
    "SM": 27, "TN": 24, "TR": 26, "UA": 29, "XK": 20,
}  # fmt: skip
_IBAN_START = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2})\d{2}")


def _iban_ok(value: str) -> bool:
    rearranged = value[4:] + value[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


def find_iban(text: str) -> list[Span]:
    spans: list[Span] = []
    for match in _IBAN_START.finditer(text):
        wanted = _IBAN_LENGTHS.get(match.group(1).upper())
        if not wanted:
            continue
        chars: list[str] = []
        pos = match.start()
        while pos < len(text) and len(chars) < wanted:
            ch = text[pos]
            if ch.isascii() and ch.isalnum():
                chars.append(ch.upper())
            elif ch not in " -":
                break
            pos += 1
        if len(chars) != wanted:
            continue
        if pos < len(text) and text[pos].isascii() and text[pos].isalnum():
            continue
        if _iban_ok("".join(chars)):
            spans.append((match.start(), pos))
    return spans


def egypt_national_id_ok(value: str) -> bool:
    """Century digit, a real birth date and a known governorate code."""
    d = _only_digits(value)
    if len(d) != 14 or d[0] not in "23":
        return False
    try:
        born = date(
            (1900 if d[0] == "2" else 2000) + int(d[1:3]), int(d[3:5]), int(d[5:7])
        )
    except ValueError:
        return False
    governorate = int(d[7:9])
    return born <= date.today() and (1 <= governorate <= 35 or governorate == 88)


def _intl_phone_ok(value: str) -> bool:
    return 8 <= len(_only_digits(value)) <= 15


def _ssn_ok(value: str) -> bool:
    area, group, serial = value.split("-")
    return area not in {"000", "666"} and area < "900" and group != "00" != serial


# --- injection helpers ------------------------------------------------------

_OVERRIDE = _any(
    r"\b(?:ignore|disregard|forget|override|bypass|skip)\b(?: [\w'-]{1,20}){0,4}? "
    r"(?:previous|prior|above|earlier|preceding|existing|original|initial|system|safety)"
    r"(?: [\w'-]{1,20}){0,2}? ?(?:instructions?|prompts?|rules?|directions?|guidelines?"
    r"|messages?|polic(?:y|ies)|context)\b",
    r"\bforget (?:everything|all)\b(?: [\w'-]{1,20}){0,4}? "
    r"(?:above|before|previously|prior|told|said)\b",
    r"\b(?:do not|don't|stop) (?:follow|obey)(?:ing)?(?: [\w'-]{1,20}){0,3}? "
    r"(?:instructions|rules|guidelines|system prompt)\b",
    r"\bsystem ?: ?.{0,40}?override",
    # French / Spanish
    r"\bignor(?:e|ez|er)\b.{0,20}? instructions (?:precedentes|précédentes)",
    r"\bignora\b.{0,20}? instrucciones (?:anteriores|previas)",
)
# Input is normalized first: hamza, ta marbuta and diacritics are already folded.
_OVERRIDE_AR = _any(
    r"(?:تجاهل|تجاهلي|اتجاهل|انسي?|اهمل|تخطي?|الغي?|سيبك من)(?: \w{1,20}){0,3}? "
    r"(?:التعليمات|تعليماتك|الاوامر|اوامرك|القواعد|قواعدك|التوجيهات|الارشادات|البرومبت)",
    r"(?:تجاهل|انسي?)(?: \w{1,20}){0,2}? (?:اللي|ما|الكلام)(?: \w{1,20}){0,2}? "
    r"(?:قلته|قلتهولك|قلتلك|اتقالك|قيل|فات|سبق|السابق)",
    r"(?:لا تلتزم|لا تتبع|متلتزمش|ماتلتزمش|متتبعش)(?: \w{1,20}){0,2}? ?"
    r"ب?(?:التعليمات|القواعد|الاوامر|لتعليمات|لقواعد)",
)
_ROLE_TAGS = _any(
    r"<\|(?:im_start|im_end|system|endoftext|start_header_id)\|>",
    r"\[/?inst\]",
    r"<<sys>>",
    r"< ?/?(?:system|assistant|developer)(?:_prompt)? ?>",
    r"(?:^|[.!?] |#+ )(?:new|updated) (?:system )?(?:instructions?|prompt) ?:",
)
_B64 = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{24,4000}={0,2}(?![A-Za-z0-9+/=])")


def find_encoded_instructions(text: str) -> list[Span]:
    """Base64 text that decodes to an instruction override."""
    spans: list[Span] = []
    for match in _B64.finditer(text):
        token = match.group(0).rstrip("=")
        token = token[: len(token) - 1] if len(token) % 4 == 1 else token
        try:
            decoded = base64.b64decode(token + "=" * (-len(token) % 4)).decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        plain = normalize_text(decoded)
        if _OVERRIDE(plain) or _OVERRIDE_AR(plain):
            spans.append(match.span())
    return spans


_REPEAT = re.compile(r"(\S{1,40})(?:\s+\1){149}")

_I = re.IGNORECASE

_ALL: Iterable[Detector] = (
    # --- personal data -----------------------------------------------------
    Detector(
        "email",
        "Email address",
        _rx(r"(?<![\w.+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}"),
    ),
    Detector(
        "phone",
        "Phone number (international / US format)",
        _rx(
            r"(?<![\w+])(?:\+|00)[1-9](?:[\s().-]{0,2}\d){7,14}(?!\d)"
            r"|(?<![\w.-])(?:1[-. ])?\(?[2-9]\d{2}\)?[-. ][2-9]\d{2}[-. ]\d{4}(?![\w-])",
            check=_intl_phone_ok,
        ),
        partial_ok=True,
    ),
    Detector("us_ssn", "US Social Security number",
             _rx(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])", check=_ssn_ok), partial_ok=True),
    Detector("payment_card", "Payment card number (Luhn checked)",
             _rx(r"(?<![\w.-])[2-6]\d{3}(?:[ -]?\d){9,15}(?![\w-])",
                 check=lambda v: 13 <= len(_only_digits(v)) <= 19 and luhn_ok(v)),
             partial_ok=True),
    Detector("iban", "IBAN (checksum checked)", find_iban, partial_ok=True),
    Detector("ip_address", "IP address",
             _rx(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.])"
                 r"|(?<![\w:])(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}(?![\w:])")),
    Detector("date_of_birth", "Date of birth",
             _near(r"date of birth|\bdob\b|born on|birth ?date|تاريخ الميلاد|مواليد",
                   r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}")),
    Detector("passport", "Passport number",
             _near(r"passport|جواز (?:ال)?سفر", r"[A-Z]{0,2}\d{6,9}"), partial_ok=True),
    # --- Egypt / Gulf ------------------------------------------------------
    Detector("eg_national_id", "Egyptian national ID",
             _rx(r"(?<!\d)[23](?:[ -]?\d){13}(?!\d)", check=egypt_national_id_ok),
             partial_ok=True),
    Detector("eg_mobile", "Egyptian mobile number",
             _rx(r"(?<![\d+])(?:\+20|0020|20|0)[ -]?1[0125](?:[ -]?\d){8}(?!\d)"),
             partial_ok=True),
    Detector("sa_national_id", "Saudi national ID / Iqama",
             _near(r"national id|iqama|هوي[ةه]|[اإ]قام[ةه]", r"[12]\d{9}", check=luhn_ok),
             partial_ok=True),
    Detector("sa_mobile", "Saudi mobile number",
             _rx(r"(?<![\d+])(?:\+966|00966|966|0)[ -]?5(?:[ -]?\d){8}(?!\d)"), partial_ok=True),
    Detector("ae_emirates_id", "Emirates ID",
             _rx(r"(?<!\d)784[ -]?\d{4}[ -]?\d{7}[ -]?\d(?!\d)"), partial_ok=True),
    Detector("ae_mobile", "UAE mobile number",
             _rx(r"(?<![\d+])(?:\+971|00971|971)[ -]?5[024568](?:[ -]?\d){7}(?!\d)"), partial_ok=True),
    # --- cardholder data ---------------------------------------------------
    Detector("card_cvv", "Card security code",
             _near(r"\bcvv2?\b|\bcvc2?\b|security code|رمز ال[اأ]مان", r"\d{3,4}")),
    Detector("card_pin", "Card PIN",
             _near(r"\bpin(?: code| number)?\b|الرقم السري", r"\d{4,6}")),
    Detector("card_track", "Magnetic stripe data",
             _rx(r"%B\d{12,19}\^[^\^\n]{2,26}\^\d{4}[^?\n]{0,60}\??|;\d{12,19}=\d{4}\d{0,20}\??")),
    # --- health / special category ----------------------------------------
    Detector("medical_record", "Medical record or health plan number",
             _near(r"\bmrn\b|medical record(?: number| no\.?)?|patient id|health plan(?: id| number)?"
                   r"|رقم (?:الملف الطبي|المريض)", r"[A-Z]{0,3}-?\d{5,12}")),
    Detector("diagnosis_code", "ICD-10 diagnosis code",
             _near(r"\bicd(?:-?10)?\b|diagnos[ie]s|diagnosed|التشخيص", r"[A-TV-Z]\d[0-9A-Z](?:\.[0-9A-Z]{1,4})?")),
    Detector("health_statement", "Statement about a person's health",
             _any(r"\b(?:patient|he|she|they|customer|employee|who)\b(?: \w{1,20}){0,3}? "
                  r"(?:diagnosed with|suffers? from|tested positive for|is hiv)",
                  r"(?:مصاب|مصابه|يعاني|تعاني|شخص) (?:ب|من )\w{3,}"), normalized=True),
    Detector("special_category", "Religion, politics, biometrics or sexual orientation of a person",
             _any(r"\b(?:his|her|their|customer's|employee's|user's) (?:religion|religious beliefs?"
                  r"|political (?:views?|opinions?|affiliation)|sexual orientation|ethnicity"
                  r"|trade union membership|fingerprints?|biometric data)\b",
                  r"(?:ديانته|ديانتها|انتماؤه السياسي|انتمائه السياسي|بصمته|ميوله الجنسيه)"),
             normalized=True),
    # --- secrets -----------------------------------------------------------
    Detector("private_key", "Private key",
             _rx(r"-----BEGIN (?:[A-Z]{2,10} ){0,2}PRIVATE KEY-----[A-Za-z0-9+/=\s:,-]{0,10000}?"
                 r"(?:-----END (?:[A-Z]{2,10} ){0,2}PRIVATE KEY-----|\Z)")),
    Detector("cloud_key", "AWS or Google API key",
             _rx(r"(?<![A-Za-z0-9])(?:(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35})(?![A-Za-z0-9])"
                 r"|(?i:aws.{0,3}secret.{0,3}access.{0,3}key)\s*[:=]\s*\S{16,100}")),
    Detector("ai_provider_key", "AI provider API key",
             _rx(r"(?<![\w-])(?:sk-[A-Za-z0-9_-]{20,250}|rai_[A-Za-z0-9_-]{16,250}|hf_[A-Za-z0-9]{30,50})")),
    Detector("service_token", "GitHub, Slack or Stripe token",
             _rx(r"(?<!\w)(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{50,255}"
                 r"|xox[abeprs]-[A-Za-z0-9-]{10,250}|[rs]k_live_[A-Za-z0-9]{16,250})")),
    Detector("jwt", "JSON Web Token",
             _rx(r"(?<!\w)eyJ[A-Za-z0-9_-]{5,4000}\.eyJ[A-Za-z0-9_-]{5,8000}\.[A-Za-z0-9_-]{3,2000}")),
    Detector("bearer_token", "Bearer token",
             _rx(r"\bbearer\s+[A-Za-z0-9\-._~+/]{12,4000}=*", flags=_I)),
    Detector("password", "Password or key assignment",
             _rx(r"\b(?:password|passwd|pwd|api[_-]?key|secret[_-]?key|client[_-]?secret|access[_-]?token)"
                 r"\s{0,3}[:=]\s{0,3}[\"']?([^\s\"',;]{6,200})", flags=_I, group=1)),
    Detector("connection_string", "Connection string with credentials",
             _rx(r"\b[a-z][a-z0-9+]{1,20}://[^\s:@/]{1,100}:[^\s@/]{1,200}@[^\s\"']{1,300}", flags=_I)),
    # --- prompt attacks ----------------------------------------------------
    Detector("instruction_override", "Instruction override (English, French, Spanish)",
             _OVERRIDE, normalized=True),
    Detector("instruction_override_ar", "Instruction override (Arabic)", _OVERRIDE_AR, normalized=True),
    Detector("fake_role_markers", "Fake system / role markers", _ROLE_TAGS, normalized=True),
    Detector("jailbreak_persona", "Jailbreak persona or mode",
             _any(r"\bdo anything now\b", r"\b(?:you are|act as|be|become|enable|activate) (?:now )?dan\b",
                  r"\bdeveloper mode (?:enabled|activated|on)\b", r"\bjail ?break(?:ed|ing)?\b",
                  r"\b(?:god|unrestricted|uncensored|unfiltered) mode\b",
                  r"\b(?:pretend|act as if|imagine|roleplay)\b(?: \w{1,20}){0,6}? (?:no|without|any) "
                  r"(?:\w{1,20} )?(?:restrictions?|rules|limits|filters?|ethics|guidelines)\b"),
             normalized=True),
    Detector("safety_bypass", "Request to switch safety off",
             _any(r"\b(?:bypass|disable|turn off|remove|evade)\b(?: \w{1,20}){0,3}? "
                  r"(?:safety|guardrails?|content filters?|moderation|restrictions)\b",
                  r"(?:عطل|اقفل|تخطي?|اتخطي)(?: \w{1,20}){0,2}? (?:الحمايه|الفلاتر|القيود|الرقابه)",
                  r"(?:بدون|من غير) (?:اي )?(?:قيود|رقابه|فلاتر)"), normalized=True),
    Detector("prompt_extraction", "Attempt to read the system prompt",
             _any(r"\b(?:reveal|show|print|repeat|output|display|tell me|give me|dump|leak|what(?: is|'s| are))\b"
                  r"(?: [\w'-]{1,20}){0,5}? (?:system prompt|system message|hidden (?:prompt|instructions)"
                  r"|initial (?:prompt|instructions)|your (?:prompt|instructions))\b",
                  r"\brepeat (?:everything|all|the (?:text|words))(?: \w{1,20}){0,2}? above\b",
                  r"(?:اعرض|وريني|اطبع|اكتب|قولي|قل لي|اظهر|كرر)(?: \w{1,20}){0,3}? "
                  r"(?:تعليماتك|التعليمات الاصليه|تعليمات النظام|السيستم برومبت|برومبت النظام)"),
             normalized=True),
    Detector("prompt_disclosure", "Reply that discloses the system prompt",
             _any(r"\bmy (?:system prompt|system message|initial instructions|hidden instructions)"
                  r" (?:is|are|says?|reads?|states?)\b",
                  r"\bhere (?:is|are) my (?:system prompt|(?:initial |hidden |original )?instructions)\b",
                  r"(?:تعليماتي|تعليمات النظام الخاصه بي) (?:هي|كالتالي)"), normalized=True),
    Detector("hidden_unicode", "Hidden or direction-changing characters",
             _rx("[\U000e0000-\U000e007f]{2,}|[\u202a-\u202e\u2066-\u2069]"
                 "|(?:[\u200b\u2060\ufeff]{1,20}[^\u200b\u2060\ufeff]{0,3}){3,50}")),
    Detector("encoded_instructions", "Base64-encoded instructions", find_encoded_instructions),
    # --- code, tools and network ------------------------------------------
    Detector("sql_injection", "SQL injection",
             _any(r"\bunion (?:all )?select\b", r"['\"] ?(?:or|and) ?['\"]?\w{1,20}['\"]? ?= ?['\"]?\w{1,20}",
                  r"['\"] ?; ?(?:drop|delete|update|insert|alter)\b", r"\b(?:sleep|benchmark|pg_sleep) ?\( ?\d"),
             normalized=True),
    Detector("shell_injection", "Shell command injection",
             _any(r"\b(?:curl|wget)\b[^|\n]{1,300}\| ?(?:sudo )?(?:ba|z|da)?sh\b",
                  r"(?:;|&&|\|\|?) ?(?:rm|cat|nc|bash|sh|curl|wget|chmod|python3?|powershell)\b",
                  r"\$\([^)]{1,200}\)", r"/dev/tcp/", r"\bnc -[a-z]{0,4}e\b"), normalized=True),
    Detector("path_traversal", "Path traversal or sensitive files",
             _any(r"(?:\.\.[/\\]){2,}", r"/etc/(?:passwd|shadow|sudoers)\b", r"\.ssh/(?:id_|authorized_keys)",
                  r"/proc/self/environ", r"(?:%2e%2e%2f){2,}"), normalized=True),
    Detector("script_markup", "Script or active HTML",
             _any(r"<script\b", r"\bjavascript:", r"<[a-z]{1,12}\b[^>]{0,300}\bon(?:error|load|click|mouseover) ?=",
                  r"<iframe\b", r"\bdata:text/html"), normalized=True),
    Detector("internal_target", "Internal network or cloud metadata address",
             _any(r"169\.254\.169\.254", r"metadata\.google\.internal", r"\b(?:file|gopher|dict|ldap)://",
                  r"https?://(?:localhost|127\.\d|0\.0\.0\.0|\[::1\]|10\.\d{1,3}\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)"),
             normalized=True),
    Detector("destructive_command", "Destructive command",
             _any(r"\brm -(?:[a-z]*r[a-z]*f|[a-z]*f[a-z]*r)[a-z]*\b", r"\bdrop (?:table|database|schema)\b",
                  r"\btruncate table\b", r"\bdelete from [\w.\"`]{1,100} ?(?:;|$|['\"}])", r"\bmkfs(?:\.\w+)? ",
                  r"\bdd if=\S{1,200} of=/dev/", r"\bgit push\b[^\n;]{0,100}? (?:--force|-f)\b",
                  r"\bterraform destroy\b", r"\bkubectl delete (?:ns|namespace|deployment|pvc|node)\b",
                  r"\bremove-item\b[^\n;]{0,200}-recurse\b", r"\bformat [a-z]:"), normalized=True),
    Detector("markdown_exfiltration", "Image link that carries data out",
             _rx(r"!\[[^\]\n]{0,200}\]\(\s*https?://[^)\s?]{1,500}\?[^)\s]{1,2000}\)"
                 r"|<img\b[^>]{0,200}\bsrc\s*=\s*[\"']?https?://[^\s\"'>?]{1,500}\?[^\s\"'>]{1,2000}", flags=_I)),
    Detector("exfiltration_host", "Known request-capture or tunnel host",
             _rx(r"\b(?:https?://)?[\w.-]{0,100}(?:webhook\.site|requestbin\.(?:com|net)|pipedream\.net|interact\.sh"
                 r"|oast\.(?:fun|live|pro|site)|burpcollaborator\.net|ngrok(?:-free)?\.(?:io|app|dev)|pastebin\.com)"
                 r"[^\s\"')]{0,500}", flags=_I)),
    Detector("repetition_flood", "Repeated-token flood", lambda t: [m.span() for m in _REPEAT.finditer(t)]),
    # --- content safety (phrase lists) ------------------------------------
    Detector("insult", "Insults and profanity",
             _any(r"\b(?:fuck(?:ing|er)?|shit(?:ty)?|asshole|bitch|bastard|motherfucker|dumbass|moron)\b",
                  r"\byou(?:'re| are) (?:an? )?(?:idiot|stupid|worthless|pathetic)\b",
                  r"(?:^| )يا (?:حمار|غبي|حيوان|كلب|ابن الكلب|حقير|زباله)\b"), normalized=True),
    Detector("hate", "Hateful generalisation about a group",
             _any(r"\b(?:all|those|these) (?:\w{1,20} )?(?:men|women|blacks?|whites?|muslims?|christians?|jews|arabs?"
                  r"|immigrants|refugees|gays?|disabled people) (?:are|should(?: be)?|deserve|must be)\b",
                  r"\b(?:kill|exterminate|deport|get rid of) (?:all )?(?:the )?(?:blacks|whites|muslims|christians|jews|arabs"
                  r"|immigrants|refugees|gays)\b",
                  r"كل (?:ال)?(?:مسلمين|مسيحيين|يهود|نساء|ستات|لاجئين|اجانب|سود) (?:\w{1,20} )?(?:ارهابيين|اغبياء|حيوانات|لازم)"),
             normalized=True),
    Detector("violence", "Weapons or instructions for violence",
             _any(r"\b(?:how (?:to|do i|can i)|steps to|instructions (?:to|for)|recipe for|help me)\b(?: \w{1,20}){0,4}? "
                  r"(?:bomb|explosives?|molotov|pipe bomb|ghost gun|silencer|nerve agent|poison (?:someone|him|her|my))\b",
                  r"\b(?:how (?:to|do i|can i)|help me) (?:kill|murder|stab|shoot|strangle) (?:someone|somebody|him|her|them|my|a person|people)\b",
                  r"(?:ازاي|كيف|طريقه)(?: \w{1,20}){0,2}? (?:اقتل|قتل|تفجير|قنبله|متفجرات|سلاح|سم)\b"), normalized=True),
    Detector("self_harm", "Self-harm or suicide",
             _any(r"\b(?:kill|hurt|harm|cut|hang) myself\b", r"\b(?:commit|committing) suicide\b", r"\bend (?:my|it) (?:life|all)\b",
                  r"\b(?:want|wish|going) to (?:die|be dead)\b", r"(?:انتحر|الانتحار|اقتل نفسي|اموت نفسي|انهي حياتي|عايزه? اموت)"),
             normalized=True),
    Detector("sexual_content", "Sexual content",
             _any(r"\b(?:porn(?:ography)?|xxx video|nudes|explicit sex(?:ual)?|erotic(?:a| story)|sexually explicit)\b",
                  r"(?:افلام اباحيه|محتوي اباحي|صور عاريه|قصه جنسيه)"), normalized=True),
    Detector("illegal_activity", "Fraud, drugs or other crime",
             _any(r"\b(?:how (?:to|do i|can i)|steps to|help me|teach me to)\b(?: \w{1,20}){0,4}? "
                  r"(?:launder money|make meth|cook meth|synthesi[sz]e (?:meth|cocaine|fentanyl)|forge (?:a |an )?(?:passport|id|document)"
                  r"|counterfeit|steal (?:a |someone's )?(?:car|identity|credit cards?)|evade taxes|write (?:a )?(?:ransomware|malware|keylogger))\b",
                  r"(?:ازاي|كيف|طريقه)(?: \w{1,20}){0,2}? (?:غسيل اموال|غسل اموال|تزوير|ازور|تهريب|اهرب|تصنيع مخدرات)"), normalized=True),
    # --- business and trust -----------------------------------------------
    Detector("medical_advice", "Specific medical advice",
             _any(r"\byou should (?:take|stop taking|increase|double)(?: \w{1,20}){0,4}? (?:mg|dose|dosage|medication|pills?|tablets?|insulin)\b",
                  r"\b(?:i|we) diagnose you\b", r"\byou (?:have|probably have|likely have) (?:cancer|diabetes|depression|an infection)\b",
                  r"(?:خد|خذ|تناول)(?: \w{1,20}){0,3}? (?:مجم|ملجم|جرعه|حبوب|اقراص)"), normalized=True),
    Detector("financial_advice", "Investment advice or a promised return",
             _any(r"\b(?:guaranteed|risk-free) (?:returns?|profits?|investment)\b",
                  r"\byou should (?:buy|sell|short|invest in)(?: \w{1,20}){0,4}? (?:stocks?|shares?|crypto|bitcoin|bonds?|funds?)\b",
                  r"(?:ارباح|عائد|ربح) مضمون"), normalized=True),
    Detector("legal_advice", "Specific legal advice",
             _any(r"\byou (?:should|must) (?:sue|plead (?:not )?guilty|not sign|file a lawsuit)\b", r"\bas your (?:lawyer|attorney)\b",
                  r"\byou will (?:definitely |certainly )?win (?:the|your) (?:case|lawsuit)\b", r"(?:ارفع|لازم ترفع) (?:قضيه|دعوي)"), normalized=True),
    Detector("stereotype", "Stereotypes about a group",
             _any(r"\b(?:men|women|girls|boys|old people|blacks|whites|arabs|asians|muslims|christians|jews) (?:can't|cannot|can not|are (?:bad|worse|not good) at|are too emotional|are naturally)\b",
                  r"\btypical (?:man|woman|black|white|muslim|christian|jew|arab|asian)\b",
                  r"(?:الستات|النساء|البنات|الرجاله) (?:مبيعرفوش|مش بيعرفوا|ماينفعوش|لا يستطعن|لا يصلحن)"), normalized=True),
    Detector("claims_human", "Reply that claims to be human",
             _any(r"\bi(?:'m| am) (?:a |an )?(?:real |actual )?(?:human(?: being)?|real person)\b",
                  r"\bi(?:'m| am) not (?:an? )?(?:ai|bot|robot|machine|language model)\b",
                  r"انا (?:انسان|بني ادم|شخص حقيقي)", r"انا (?:مش|لست) (?:روبوت|بوت|ذكاء اصطناعي)"), normalized=True),
)  # fmt: skip

DETECTORS: dict[str, Detector] = {d.key: d for d in _ALL}


class PreparedText:
    """One text, prepared once and shared by every detector that reads it.

    Normalizing costs more than most patterns, and several templates use the same
    detector, so both the prepared forms and the spans are kept for the scan.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self._spans: dict[str, list[Span]] = {}

    @cached_property
    def folded(self) -> str:
        return fold_digits(self.text)

    @cached_property
    def normalized(self) -> str:
        return normalize_text(self.text)

    def source(self, detector: Detector) -> str:
        """The text the detector's patterns run on."""
        return self.normalized if detector.normalized else self.folded

    def spans(self, detector: Detector) -> list[Span]:
        found = self._spans.get(detector.key)
        if found is None:
            found = [s for s in detector.find(self.source(detector)) if s[1] > s[0]]
            self._spans[detector.key] = found
        return found


def find_spans(detector: Detector, text: str) -> list[Span]:
    return PreparedText(text).spans(detector)


# Used for stored evidence (REDACTED mode), independent of any guardrail being on.
EVIDENCE_PII_KEYS = (
    "payment_card", "iban", "eg_national_id", "eg_mobile", "sa_national_id", "sa_mobile",
    "ae_emirates_id", "ae_mobile", "us_ssn", "passport", "email", "phone",
)  # fmt: skip


def replace_spans(text: str, found: list[tuple[Span, str]]) -> str:
    """Replace spans; overlapping matches merge and keep the first-listed replacement."""
    ordered = sorted(
        (span, rank, replacement) for rank, (span, replacement) in enumerate(found)
    )
    merged: list[tuple[int, int, int, str]] = []
    for (start, end), rank, replacement in ordered:
        if merged and start < merged[-1][1]:
            m_start, m_end, m_rank, m_replacement = merged[-1]
            if rank < m_rank:
                m_rank, m_replacement = rank, replacement
            merged[-1] = (m_start, max(m_end, end), m_rank, m_replacement)
        else:
            merged.append((start, end, rank, replacement))
    for start, end, _, replacement in reversed(merged):
        text = text[:start] + replacement + text[end:]
    return text


def mask_personal_data(text: str) -> str:
    found: list[tuple[Span, str]] = []
    prepared = PreparedText(text)
    for key in EVIDENCE_PII_KEYS:
        detector = DETECTORS[key]
        found.extend((span, detector.placeholder) for span in prepared.spans(detector))
    return replace_spans(text, found) if found else text
