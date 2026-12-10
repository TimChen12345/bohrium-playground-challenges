#!/usr/bin/env python3
"""Shared helpers for the discussion-drafting skill.

Pure standard library, no network, no third-party imports.
Every function is deliberately tolerant: the skill must run on unseen case
layouts, so discovery and parsing fail soft and report what is missing
instead of raising.
"""

from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RULES_PATH = os.path.join(ROOT, "config", "rules.json")

# Candidate roots, in priority order. The evaluator installs the skill at
# /skills/weekly-skill and runs cases from the task workdir (usually /app).
SEARCH_ROOTS = [
    os.environ.get("CASE_ROOT", ""),
    "/app",
    "/app/environment",
    "/app/cases",
    "/work",
    "/workspace",
    os.getcwd(),
]
MAX_DEPTH = 4
MAX_ENTRIES = 4000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-']*")
NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
SENT_SPLIT_RE = re.compile(r"(?<=[。！？；!?;])")


# ---------------------------------------------------------------- rules


def load_rules(path=None):
    """Load config/rules.json; return an empty-but-valid skeleton on failure."""
    path = path or RULES_PATH
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rules = json.load(fh)
    except OSError as exc:
        print(f"[warn] rules not loaded ({path}): {exc}", file=sys.stderr)
        rules = {}
    rules.setdefault("scope", {})
    rules.setdefault("anchor", {})
    rules.setdefault("categories", {})
    rules.setdefault("patterns", [])
    rules.setdefault("delivery", {})
    return rules


# ------------------------------------------------------------ discovery


def _walk_json_inputs(roots):
    seen = []
    count = 0
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        base_depth = root.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            if dirpath.count(os.sep) - base_depth >= MAX_DEPTH:
                dirnames[:] = []
            for name in filenames:
                count += 1
                if count > MAX_ENTRIES:
                    return seen
                if name == "input.json":
                    seen.append(os.path.join(dirpath, name))
    return seen


def find_input(explicit=None, case_id=None):
    """Locate the case input.json.

    Returns (path, candidates). `candidates` lists every input.json found so a
    caller can disambiguate by case_id. Path is None when nothing matched.
    """
    if explicit:
        return (explicit if os.path.isfile(explicit) else None), ([explicit] if explicit else [])
    roots = [r for r in SEARCH_ROOTS if r]
    found = _walk_json_inputs(roots)
    if case_id:
        for path in found:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    if str(json.load(fh).get("case_id", "")).upper() == case_id.upper():
                        return path, found
            except (OSError, ValueError):
                continue
    return (found[0] if found else None), found


# --------------------------------------------------------------- parsing


def parse_scope(task_text, rules=None):
    """Extract the word range and any style hints from the case task string."""
    rules = rules or {}
    scope = dict(rules.get("scope", {}))
    lo = int(scope.get("default_min_chars", 350))
    hi = int(scope.get("default_max_chars", 700))
    assumed = True
    text = task_text or ""
    m = re.search(r"(\d{2,4})\s*[—–\-~～至到]\s*(\d{2,4})\s*(?:个)?字", text)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        lo, hi = min(a, b), max(a, b)
        assumed = False
    else:
        m = re.search(r"不少于\s*(\d{2,4})\s*字", text)
        if m:
            lo = int(m.group(1))
            hi = max(hi, int(lo * 1.6))
            assumed = False
    if assumed:
        # No range found in the case text: accept anything in the default span
        # instead of demanding a narrow band the case never asked for.
        target_low, target_high = lo, hi
    else:
        target_low = int(lo + (hi - lo) * float(scope.get("target_band_low", 0.75)))
        target_high = int(lo + (hi - lo) * float(scope.get("target_band_high", 0.95)))
    style = []
    for key, label in (
        ("中文", "zh"),
        ("英文", "en"),
        ("讨论", "discussion"),
        ("完整正文", "full_body"),
        ("只输出", "body_only"),
        ("不联网", "offline"),
    ):
        if key in text:
            style.append(label)
    return {
        "min_chars": lo,
        "max_chars": hi,
        "target_low": target_low,
        "target_high": target_high,
        "assumed": assumed,
        "style": style,
        "raw": text,
    }


MATERIAL_ROLE_HINTS = [
    ("evidence", "evidence"),
    ("outline", "outline"),
    ("record", "evidence"),
    ("result", "evidence"),
    ("提", "outline"),
]


def _role_of(path):
    name = os.path.basename(path).lower()
    for hint, role in MATERIAL_ROLE_HINTS:
        if hint in name:
            return role
    return "other"


def load_materials(input_path, spec):
    """Resolve the `materials` list against `material_base` (case-relative)."""
    base_dir = os.path.dirname(os.path.abspath(input_path))
    material_base = spec.get("material_base") or ""
    if material_base and material_base.startswith("相对"):
        base_dir = os.path.dirname(os.path.abspath(input_path))
    entries, missing = [], []
    for rel in spec.get("materials") or []:
        path = os.path.normpath(os.path.join(base_dir, rel))
        if not os.path.isfile(path):
            missing.append(path)
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            missing.append(f"{path} ({exc})")
            continue
        entries.append({"path": path, "rel": rel, "role": _role_of(path), "chars": len(text), "text": text})
    return entries, missing


def load_case(input_path):
    """Read input.json and its materials into one dictionary."""
    with open(input_path, "r", encoding="utf-8") as fh:
        spec = json.load(fh)
    rules = load_rules()
    materials, missing = load_materials(input_path, spec)
    return {
        "input_path": os.path.abspath(input_path),
        "case_dir": os.path.dirname(os.path.abspath(input_path)),
        "case_id": spec.get("case_id"),
        "task": spec.get("task", ""),
        "output_mode": spec.get("output_mode"),
        "network": spec.get("network"),
        "scope": parse_scope(spec.get("task", ""), rules),
        "materials": materials,
        "missing": missing,
        "spec": spec,
    }


# --------------------------------------------------------------- metrics


def metrics(text):
    text = text or ""
    cjk = len(CJK_RE.findall(text))
    latin = len(LATIN_WORD_RE.findall(text))
    nonspace = len(re.sub(r"\s", "", text))
    return {
        "cjk": cjk,
        "latin_words": latin,
        "nonspace": nonspace,
        "composite": cjk + latin,
        "numbers": len(NUMBER_RE.findall(text)),
    }


def paragraphs(text):
    blocks = [b.strip() for b in re.split(r"\n\s*\n", (text or "").strip())]
    return [b for b in blocks if b]


def sentences(text):
    """Split on Chinese sentence terminators and newlines, keeping offsets."""
    out = []
    cursor = 0
    for block in re.split(r"(\n)", text or ""):
        if block == "\n":
            cursor += 1
            continue
        start = 0
        for m in SENT_SPLIT_RE.finditer(block):
            chunk = block[start:m.end()]
            if chunk.strip():
                out.append({"text": chunk.strip(), "start": cursor + start, "end": cursor + m.end()})
            start = m.end()
        tail = block[start:]
        if tail.strip():
            out.append({"text": tail.strip(), "start": cursor + start, "end": cursor + len(block)})
        cursor += len(block)
    return out


# ---------------------------------------------------------------- anchors


def anchor_hits(sentence, rules):
    """Return which concrete anchors a sentence carries (numbers, design, stats)."""
    rules = rules or {}
    anchor = rules.get("anchor", {})
    hits = []
    if sentence and re.search(anchor.get("numeric", r"[0-9]"), sentence):
        hits.append("numeric")
    for token in anchor.get("stat", []):
        if token and token in sentence:
            hits.append(f"stat:{token}")
    for token in anchor.get("design", []):
        if token and token in sentence:
            hits.append(f"design:{token}")
    for token in anchor.get("unit", []):
        if token and token in sentence:
            hits.append(f"unit:{token}")
    return hits


def evidence_lines(text, limit=120):
    """Pick evidence lines that carry numbers, groups, null results or design terms."""
    keys = ("95%", "CI", "P=", "p=", "组", "未", "无", "不显著", "显著", "随机", "对照",
            "中心", "批次", "放大", "验证", "n=", "N=", "例", "倍", "%", "vs", "VS")
    picked = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or len(line) > 400:
            continue
        if NUMBER_RE.search(line) or any(k in line for k in keys):
            picked.append(line)
        if len(picked) >= limit:
            break
    return picked


def numbers_in(text):
    out = []
    for m in NUMBER_RE.finditer(text or ""):
        value = m.group(0).lstrip("-")
        if value not in out:
            out.append(value)
    return out


def write_json(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path
