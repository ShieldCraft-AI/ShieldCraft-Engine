from __future__ import annotations
import hashlib
import re
from typing import List, Dict

KEYWORDS = [
    "must",
    "must not",
    "must never",
    "requires",
    "should",
    "refuse",
    "refusal",
    "unsafe",
    "no-touch",
    "no touch",
    "no safe"]


def _det_hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:12]


def _sentences(text: str) -> List[str]:
    """Backward-compat wrapper — returns sentence text only."""
    return [s for s, _ in _sentences_with_ptrs(text)]


def _section_slug(heading: str) -> str:
    """Convert a heading string to a lowercase, underscore-delimited slug."""
    slug = re.sub(r'[^a-z0-9]+', '_', heading.rstrip(':').lower()).strip('_')
    return slug or 'section'


def _sentences_with_ptrs(text: str) -> List[tuple]:
    """Return (sentence_text, ptr) pairs with section-aware JSON-pointer ptrs.

    Ptr format: ``/section_{slug}/sentence_{N}`` (0-based within section).
    Lines before the first heading use slug ``preamble``.
    This replaces the generic ``/interpreted`` sentinel so every item has a
    real, traceable lineage path back to the originating spec region.
    """
    text = text.replace('\r\n', '\n')
    result: List[tuple] = []
    current_slug = 'preamble'
    # Per-section sentence counter so ptrs restart at 0 per section.
    counters: dict = {}

    for raw in text.split('\n'):
        raw = raw.strip()
        if not raw:
            continue
        # Heading: line ending in ':' or short ALL-CAPS line — advance section.
        if raw.endswith(':') or (len(raw) < 80 and raw.upper() == raw and len(raw) > 3):
            current_slug = _section_slug(raw)
            continue
        # Bullet
        m = re.match(r'^(?:[-*]\s+)(.+)', raw)
        if m:
            line = m.group(1).strip()
        else:
            # Numbered list item
            m = re.match(r'^(?:\d+\.|\d+\))\s*(.+)', raw)
            line = m.group(1).strip() if m else raw
        # Split paragraphs into individual sentences.
        for p in re.split(r'(?<=[.!?])\s+', line):
            p = p.strip()
            if not p:
                continue
            idx = counters.get(current_slug, 0)
            counters[current_slug] = idx + 1
            ptr = f'/section_{current_slug}/sentence_{idx}'
            result.append((p, ptr))
    return result


def _is_json_structural(s: str) -> bool:
    """Return True if *s* is a raw JSON structural token, not meaningful prose.

    Filters out lines like ``{``, ``}``, ``},``, ``],``, ``"key": {`` that the
    interpreter would otherwise mis-classify as checklist requirements when run
    on the text of a JSON spec file.
    """
    s = s.strip()
    if not s:
        return True
    # Pure brackets, braces or commas (optionally trailed by a comma)
    if re.match(r'^[\{\}\[\],\s]+$', s):
        return True
    # JSON key-value lines: "identifier": <anything>
    # These look like  "mandatory": true,  or  "steps": [
    # We keep them only if the value part contains normative prose keywords.
    m = re.match(r'^"[a-zA-Z_][^"]*"\s*:(.*)$', s)
    if m:
        remainder = m.group(1).strip().rstrip(',').strip('"').lower()
        norm_kw = {"must", "never", "requires", "should", "refuse", "must not"}
        if not any(k in remainder for k in norm_kw):
            return True
    return False


def interpret_spec(raw_input: str) -> List[Dict]:
    """Interpret free-text spec into a list of ChecklistItem v1 dicts.

    Always returns a non-empty list. Deterministic segmentation and IDs.

    ChecklistItem fields: id, claim, obligation, risk_if_false, confidence, evidence_ref
    """
    if raw_input is None:
        raw_input = ""
    text = str(raw_input)
    candidates = []

    pieces = _sentences_with_ptrs(text)

    for i, (p, ptr) in enumerate(pieces):
        if _is_json_structural(p):
            continue
        low = p.lower()
        # Determine obligation and confidence
        found_kw = any(kw in low for kw in KEYWORDS)
        confidence = "low"
        obligation = None
        risk = None
        if found_kw:
            # stronger confidence for explicit obligations
            confidence = "medium"
            obligation = p
            # heuristically extract risk phrases
            if "refuse" in low or "no-touch" in low or "no touch" in low or "unsafe" in low or "no safe" in low:
                risk = "unsafe_to_act"
        else:
            # make a claim if no explicit obligation
            obligation = p
            confidence = "low"

        cid = _det_hash(f"{i}:{p}")
        candidates.append({
            "id": cid,
            "claim": p,
            "obligation": obligation,
            "risk_if_false": risk,
            "confidence": confidence,
            "evidence_ref": {"ptr": ptr, "excerpt_hash": _det_hash(p)}
        })

    # Ensure never empty: synthesize from first line if needed
    if not candidates:
        s = (text or "no content").strip()
        cid = _det_hash(s or "empty")
        candidates.append({
            "id": cid,
            "claim": s or "(no content)",
            "obligation": s or "(no content)",
            "risk_if_false": None,
            "confidence": "low",
            "evidence_ref": {"ptr": "/preamble/sentence_0", "excerpt_hash": _det_hash(s or "empty")}
        })

    return candidates


# Backwards-compatible export of the lower-level raw interpreter
try:
    # import late to avoid circular imports during package import-time
    from .interpreter import interpret_raw_spec  # type: ignore
except Exception:
    # Best-effort: if the module isn't available during some import flows, ignore
    interpret_raw_spec = None

try:
    from .raw_interpreter import RawSpecInterpreter  # type: ignore
except Exception:
    RawSpecInterpreter = None
