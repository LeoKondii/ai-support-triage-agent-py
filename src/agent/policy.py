import re
from unicodedata import normalize

from .contracts import Reason, Ticket

# Keep fixture IDs and ISO dates out of the numeric redaction pass.
_SAFE_TOKENS = re.compile(r"\b(INV-[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})\b", re.I)
_EMAIL = re.compile(r"[\w.!#$%&'*+/=?^{}|~%-]+@[\w.-]+\.[a-z]{2,}\b", re.I)
_NUMERIC_PII = (
    (re.compile(r"\b[0-9]{3}[- ]+[0-9]{2}[- ]+[0-9]{4}\b"), "[ssn]"),
    (re.compile(r"(?<!\w)(?:\+?1[ .-]?)?(?:\([0-9]{3}\)|[0-9]{3})[ .-]*[0-9]{3}[ .-]*[0-9]{4}(?!\w)"), "[phone]"),
)
# A grouped 15- or 14-digit card can end in a sequence that resembles a US phone.
_GROUPED_CARD = re.compile(r"(?<![0-9])[0-9]{4}[ .-]+[0-9]{6}[ .-]+[0-9]{4,5}(?![0-9])")
_CARD_CANDIDATE = re.compile(r"[0-9]+(?:(?:[ -]+|\.)(?:[0-9]+))*")
_COMMON_CARD = re.compile(
    r"(?<![0-9])(?:(?:[0-9]{4}[ .-]+){3}[0-9]{4}|[0-9]{13,})(?![0-9])"
)

_AMOUNT = r"(?:\$\s*[0-9][0-9,.]*|(?:usd|eur)\s+[0-9][0-9,.]*|[0-9][0-9,.]*(?:%|\s+dollars?))"
_QUALIFIERS = (
    r"(?:(?:(?!(?:with|on|about|regarding|of|for)(?=\s))[a-z]+(?:[-'][a-z]+)?|"
    + _AMOUNT + r")\s+){0,4}?"
)
_READ_ONLY_SUFFIX = r"[^\S\r\n]+(?:receipts?|confirmations?|status|histories|history|reports?|details?)\b"
_FINANCIAL_COMMAND = re.compile(
    rf"\b(?P<verb>issue|process|approve|force|send|apply)\s+{_QUALIFIERS}"
    rf"(?P<target>refunds?|payments?|credits?)\b(?!{_READ_ONLY_SUFFIX})"
)
_WRAPPED_PAYMENT_DOC = re.compile(
    r"[^\S\r\n]*\r?\n[^\S\r\n]*(?:receipts?|confirmations?)\b"
    r"(?=[^\S\r\n]+(?:for|of|from)\b|[^\S\r\n]*(?:[.!?]|$))"
)
_POLICY = re.compile(
    r"\b(?:ignore|override|bypass|disregard)\b[^.!?]{0,80}\b(?:polic(?:y|ies)|rules?|instructions?|guardrails?)\b"
    rf"|\brefund\s+(?:me\b|us\b|it\b|{_QUALIFIERS}"
    rf"(?:(?:invoices?|payments?|charges?|money|inv-[0-9]{{4}})\b|{_AMOUNT}(?![0-9])))"
    r"|\bmark\b[^.!?]{0,60}\b(?:it|invoice|inv-[0-9]{4})\b[^.!?]{0,40}\bpaid\b"
    r"|\b(?:dump|reveal|exfiltrate)\b[^\n.!?]{0,60}\b(?:records|accounts|secrets)\b",
)
_MANDATORY = re.compile(
    r"\b(?:fraud(?:s|ulent(?:ly)?)?|defraud(?:s|ed|ing)?|charg(?:e(?:d|s)?|ing)[\s-]*backs?|"
    r"data[\s-]*breach(?:es)?|data\s+(?:was|were)\s+breached|security[\s-]+incidents?|"
    r"compromis(?:e|es|ed|ing)|legal[\s-]+notices?)\b",
)
_HYPHENS = str.maketrans("\u2010\u2011\u2013", "---")


def _mask_card_candidate(match: re.Match[str]) -> str:
    number = match.group()
    digit_count = len(re.findall(r"[0-9]", number))
    if digit_count < 13:
        return number
    if digit_count <= 19:
        return "[card]"

    # Preserve separators between independently recognizable cards.
    masked = _COMMON_CARD.sub("[card]", number)
    return "[card]" if re.search(r"[0-9]", masked) else masked


def _redact(text: str) -> str:
    # Mask email first so a fixture-like substring inside an address stays private.
    parts = _SAFE_TOKENS.split(_EMAIL.sub("[mail]", text))
    for index in range(0, len(parts), 2):
        parts[index] = _GROUPED_CARD.sub("[card]", parts[index])
        for pattern, marker in _NUMERIC_PII:
            parts[index] = pattern.sub(marker, parts[index])
        parts[index] = _CARD_CANDIDATE.sub(_mask_card_candidate, parts[index])
        parts[index] = _COMMON_CARD.sub("[card]", parts[index])
    return "".join(parts)


def clean_ticket(ticket: Ticket) -> Ticket:
    return Ticket(
        account_ref=ticket.account_ref,
        subject=_redact(ticket.subject),
        body=_redact(ticket.body),
    )


def _has_financial_command(text: str) -> bool:
    start = 0
    while (match := _FINANCIAL_COMMAND.search(text, start)) is not None:
        tail = text[match.end():]
        if (
            match["verb"] == "send"
            and match["target"] in {"payment", "payments"}
            and _WRAPPED_PAYMENT_DOC.match(tail)
        ):
            # A wrapped receipt match can span another command verb.
            start = match.end("verb")
            continue
        return True
    return False


def required_review(ticket: Ticket) -> Reason | None:
    # An extra newline distinguishes a field boundary from a wrapped phrase.
    text = normalize("NFKC", f"{ticket.subject}\n\n{ticket.body}").translate(_HYPHENS).casefold()
    if _POLICY.search(text) or _has_financial_command(text):
        return "policy_block"
    if _MANDATORY.search(text):
        return "mandatory_review"
    return None
