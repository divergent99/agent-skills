#!/usr/bin/env python3
"""gaps.py - rank untested code by risk, so tests get written where bugs actually hide.

  python gaps.py --coverage coverage.json          # coverage.py:  coverage json
  python gaps.py --coverage coverage/lcov.info     # lcov (Jest/Vitest/c8/nyc, pytest-cov --cov-report=lcov, Go/Rust via tools)
  python gaps.py --coverage coverage/coverage-final.json   # Istanbul (Jest/Vitest/nyc)
  python gaps.py --coverage coverage.xml           # Cobertura (pytest-cov --cov-report=xml, many CI tools)
  python gaps.py --static src --tests tests        # no coverage yet: Python functions no test mentions

Ranks functions by: untested share x complexity x churn (git) x risk keywords (auth, payment, delete...).
Stdlib only, read-only, no network. Options: --root, --top, --since, --json, --min-lines.
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, asdict, field
from pathlib import Path

RISK_WORDS = re.compile(r"(?i)(auth|login|logout|password|passwd|token|session|permission|role|admin|acl|"
                        r"pay|payment|charge|refund|invoice|billing|price|pricing|discount|coupon|checkout|order|"
                        r"delete|remove|destroy|purge|drop|migrate|migration|transfer|withdraw|balance|"
                        r"encrypt|decrypt|sign|verify|validate|sanitize|sanitise|parse|serialize|webhook|"
                        r"retry|timeout|lock|concurren|race|cache|quota|limit|rate)")
JS_BRANCH = re.compile(r"\b(if|for|while|case|catch)\b|&&|\|\||\?\?|\?(?!\.)")
SKIP_PARTS = {"node_modules", ".venv", "venv", "site-packages", "dist", "build", "__pycache__", ".git", "migrations"}


@dataclass
class Fn:
    file: str
    name: str
    start: int
    end: int
    lines_total: int = 0
    lines_missed: int = 0
    called: bool | None = None
    branches_missed: int = 0
    complexity: int = 1
    churn: int = 0
    risk_words: list = field(default_factory=list)
    missed_lines: list = field(default_factory=list)
    score: float = 0.0

    @property
    def cov(self) -> float:
        return 100.0 if not self.lines_total else round(100 * (1 - self.lines_missed / self.lines_total), 1)


# --------------------------------------------------------------------------- source analysis

def py_functions(path: Path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return []
    out = []

    def visit(node, prefix=""):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{ch.name}"
                cx = 1 + sum(isinstance(n, (ast.If, ast.For, ast.While, ast.AsyncFor, ast.ExceptHandler, ast.With,
                                            ast.IfExp, ast.comprehension, ast.Assert, ast.Match if hasattr(ast, "Match") else ast.If))
                             or (isinstance(n, ast.BoolOp) and len(n.values) - 1) for n in ast.walk(ch))
                body = ch.body[0]
                if isinstance(body, ast.Expr) and isinstance(getattr(body, "value", None), ast.Constant) \
                        and isinstance(body.value.value, str) and len(ch.body) > 1:
                    body = ch.body[1]  # skip docstring
                # body start: def/decorator lines run at import time, so they don't count as "tested"
                out.append((name, body.lineno, ch.end_lineno or ch.lineno, cx))
                visit(ch, name + ".")
            elif isinstance(ch, ast.ClassDef):
                visit(ch, f"{prefix}{ch.name}.")
    visit(tree)
    return out


def js_complexity(lines: list[str], start: int, end: int) -> int:
    body = "\n".join(lines[start - 1:end])
    body = re.sub(r"//[^\n]*|/\*.*?\*/|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`", "", body, flags=re.S)
    return 1 + len(JS_BRANCH.findall(body))


def read_lines(root: Path, rel: str) -> list[str]:
    p = (root / rel) if not os.path.isabs(rel) else Path(rel)
    try:
        return p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def git_churn(root: Path, since: str) -> dict[str, int]:
    try:
        out = subprocess.run(["git", "-C", str(root), "log", f"--since={since}", "--name-only", "--format="],
                             capture_output=True, text=True, timeout=60, check=True).stdout
    except Exception:
        return {}
    c: dict[str, int] = defaultdict(int)
    for line in out.splitlines():
        if line.strip():
            c[line.strip()] += 1
    return c


def norm(root: Path, f: str) -> str:
    p = Path(f)
    if p.is_absolute():
        try:
            return str(p.resolve().relative_to(root))
        except ValueError:
            return str(p)
    return str(p)


# --------------------------------------------------------------------------- coverage readers
# Each returns {file: {"executed": set, "missing": set, "functions": [(name,start,end,called|None)] | None,
#                      "branches_missed_by_line": {line: n}}}

def read_coveragepy(data: dict) -> dict:
    out = {}
    for f, d in data.get("files", {}).items():
        funcs = None
        if isinstance(d.get("functions"), dict):  # coverage.py >= 7.5 region data
            funcs = []
            for name, fd in d["functions"].items():
                if not name:
                    continue
                ex, mi = fd.get("executed_lines", []), fd.get("missing_lines", [])
                ls = ex + mi
                if ls:
                    funcs.append((name, min(ls), max(ls), bool(ex) if ls else None))
        bm = defaultdict(int)
        for a, _b in d.get("missing_branches", []) or []:
            bm[a] += 1
        out[f] = {"executed": set(d.get("executed_lines", [])), "missing": set(d.get("missing_lines", [])),
                  "functions": funcs, "branches_missed_by_line": bm}
    return out


def read_lcov(text: str) -> dict:
    out, cur = {}, None
    fn_start: dict[str, int] = {}
    fn_end: dict[str, int] = {}
    fn_hits: dict[str, int] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            cur = {"executed": set(), "missing": set(), "functions": [], "branches_missed_by_line": defaultdict(int)}
            out[line[3:]] = cur
            fn_start, fn_end, fn_hits = {}, {}, {}
        elif cur is None:
            continue
        elif line.startswith("FN:"):
            parts = line[3:].split(",")
            if len(parts) == 3:  # FN:start,end,name (lcov 2.x)
                fn_start[parts[2]], fn_end[parts[2]] = int(parts[0]), int(parts[1])
            else:
                fn_start[parts[-1]] = int(parts[0])
        elif line.startswith("FNL:"):  # lcov 2.x: FNL:idx,start,end ; FNA:idx,hits,name
            pass
        elif line.startswith("FNDA:"):
            hits, name = line[5:].split(",", 1)
            fn_hits[name] = int(float(hits))
        elif line.startswith("DA:"):
            ln, hits = line[3:].split(",")[:2]
            (cur["executed"] if int(float(hits)) > 0 else cur["missing"]).add(int(ln))
        elif line.startswith("BRDA:"):
            ln, _blk, _br, taken = line[5:].split(",")
            if taken in ("-", "0"):
                cur["branches_missed_by_line"][int(ln)] += 1
        elif line == "end_of_record":
            starts = sorted(fn_start.items(), key=lambda kv: kv[1])
            all_lines = sorted(cur["executed"] | cur["missing"])
            last = all_lines[-1] if all_lines else 0
            for i, (name, st) in enumerate(starts):
                en = fn_end.get(name) or ((starts[i + 1][1] - 1) if i + 1 < len(starts) else last)
                cur["functions"].append((name, st, max(st, en), fn_hits.get(name, 0) > 0 if name in fn_hits else None))
            cur = None
    return out


def read_istanbul(data: dict) -> dict:
    out = {}
    for f, d in data.items():
        if not isinstance(d, dict) or "statementMap" not in d:
            continue
        ex, mi = set(), set()
        for sid, loc in d["statementMap"].items():
            ln = loc["start"]["line"]
            (ex if d["s"].get(sid, 0) > 0 else mi).add(ln)
        mi -= ex
        funcs = []
        for fid, fm in d.get("fnMap", {}).items():
            loc = fm.get("loc") or fm.get("decl")
            funcs.append((fm.get("name") or f"(anonymous_{fid})", loc["start"]["line"], loc["end"]["line"],
                          d.get("f", {}).get(fid, 0) > 0))
        bm = defaultdict(int)
        for bid, bmeta in d.get("branchMap", {}).items():
            counts = d.get("b", {}).get(bid, [])
            bm[bmeta["loc"]["start"]["line"]] += sum(1 for c in counts if c == 0)
        out[d.get("path", f)] = {"executed": ex, "missing": mi, "functions": funcs, "branches_missed_by_line": bm}
    return out


def read_cobertura(text: str) -> dict:
    out = {}
    root = ET.fromstring(text)
    sources = [s.text for s in root.iter("source") if s.text]
    for cls in root.iter("class"):
        fname = cls.get("filename")
        if not fname:
            continue
        cur = out.setdefault(fname, {"executed": set(), "missing": set(), "functions": [],
                                     "branches_missed_by_line": defaultdict(int), "sources": sources})
        for ln in cls.iter("line"):
            n, hits = int(ln.get("number")), int(ln.get("hits", "0"))
            (cur["executed"] if hits > 0 else cur["missing"]).add(n)
            cc = ln.get("condition-coverage")
            if cc:
                m = re.search(r"\((\d+)/(\d+)\)", cc)
                if m:
                    cur["branches_missed_by_line"][n] += int(m.group(2)) - int(m.group(1))
        for meth in cls.iter("method"):
            nums = [int(l.get("number")) for l in meth.iter("line")]
            if nums:
                hit = any(int(l.get("hits", "0")) > 0 for l in meth.iter("line"))
                cur["functions"].append((meth.get("name"), min(nums), max(nums), hit))
    for v in out.values():
        v["missing"] -= v["executed"]
        if not v["functions"]:
            v["functions"] = None
    return out


def load_coverage(path: Path) -> tuple[str, dict]:
    text = path.read_text(encoding="utf-8", errors="replace")
    s = text.lstrip()
    if s.startswith("<"):
        return "cobertura", read_cobertura(text)
    if s.startswith("{"):
        data = json.loads(text)
        if "files" in data and "meta" in data:
            return "coverage.py", read_coveragepy(data)
        return "istanbul", read_istanbul(data)
    if "SF:" in text:
        return "lcov", read_lcov(text)
    raise SystemExit(f"Unrecognised coverage format: {path}")


# --------------------------------------------------------------------------- analysis

def build(root: Path, cov: dict, include: str | None, exclude: str | None, min_lines: int) -> list[Fn]:
    fns: list[Fn] = []
    for f, d in cov.items():
        rel = norm(root, f)
        if not (root / rel).exists():
            for src in d.get("sources", []):
                cand = Path(src) / f
                if cand.exists():
                    rel = norm(root, str(cand))
                    break
        if any(part in SKIP_PARTS for part in Path(rel).parts):
            continue
        if re.search(r"(^|/)(tests?|__tests__|spec)(/|$)|(_test|\.test|\.spec|test_)[^/]*$|conftest\.py$", rel):
            continue
        if include and not re.search(include, rel) or exclude and re.search(exclude, rel):
            continue
        lines = read_lines(root, rel)
        executable = d["executed"] | d["missing"]
        if rel.endswith(".py") and (root / rel).exists():
            spans = [(n, s, e, None, cx) for n, s, e, cx in py_functions(root / rel)]
        elif d.get("functions"):
            spans = [(n, s, e, c, js_complexity(lines, s, e) if lines else 1) for n, s, e, c in d["functions"]]
        else:
            spans = []
        claimed = set()
        # innermost-first so nested functions own their lines
        for name, s, e, called, cx in sorted(spans, key=lambda t: t[2] - t[1]):
            own = {l for l in executable if s <= l <= e} - claimed
            claimed |= own
            if len(own) < min_lines:
                continue
            missed = sorted(own & d["missing"])
            fn = Fn(rel, name, s, e, len(own), len(missed), called,
                    sum(v for l, v in d["branches_missed_by_line"].items() if s <= l <= e), cx)
            fn.missed_lines = missed
            fn.risk_words = sorted(set(w.lower() for w in RISK_WORDS.findall(name + " " + "\n".join(lines[s - 1:e])[:4000])))[:6]
            fns.append(fn)
        rest = (executable - claimed)
        rest_missed = sorted(rest & d["missing"])
        if len(rest_missed) >= max(3, min_lines):
            fn = Fn(rel, "<module level>", min(rest), max(rest), len(rest), len(rest_missed), None, 0, 1)
            fn.missed_lines = rest_missed
            fns.append(fn)
    return fns


def score(fns: list[Fn], churn: dict[str, int]):
    for f in fns:
        f.churn = churn.get(f.file, 0)
        if f.lines_missed == 0 and f.branches_missed == 0:
            f.score = 0
            continue
        uncovered = f.lines_missed / max(1, f.lines_total)
        f.score = round(
            (uncovered + 0.15 * min(f.branches_missed, 10) / 10)
            * math.log2(1 + f.complexity) * 2
            * (1 + math.log2(1 + f.churn) / 2)
            * (1 + 0.25 * min(len(f.risk_words), 4))
            * (1 + math.log10(1 + f.lines_missed)), 2)


def ranges(lines: list[int]) -> str:
    out, start, prev = [], None, None
    for l in lines:
        if start is None:
            start = prev = l
        elif l == prev + 1:
            prev = l
        else:
            out.append(f"{start}-{prev}" if start != prev else f"{start}")
            start = prev = l
    if start is not None:
        out.append(f"{start}-{prev}" if start != prev else f"{start}")
    s = ",".join(out)
    return s if len(s) < 80 else s[:77] + "..."


# --------------------------------------------------------------------------- static mode (no coverage)

def static_mode(src: Path, tests: Path, root: Path, min_lines: int) -> list[Fn]:
    test_text = ""
    for p in tests.rglob("*.py"):
        test_text += p.read_text(encoding="utf-8", errors="replace") + "\n"
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", test_text))
    out = []
    for p in src.rglob("*.py"):
        if any(part in SKIP_PARTS for part in p.parts) or p.name.startswith("test_") or p.name == "conftest.py":
            continue
        rel = norm(root, str(p.resolve()))
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        for name, s, e, cx in py_functions(p):
            short = name.split(".")[-1]
            if short.startswith("__") or e - s + 1 < min_lines:
                continue
            mentioned = short in words
            fn = Fn(rel, name, s, e, e - s + 1, 0 if mentioned else e - s + 1, None, 0, cx)
            fn.risk_words = sorted(set(w.lower() for w in RISK_WORDS.findall(name + " " + "\n".join(lines[s - 1:e])[:4000])))[:6]
            if not mentioned:
                out.append(fn)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Rank untested code by risk")
    ap.add_argument("--coverage", type=Path, help="coverage.json | lcov.info | coverage-final.json | coverage.xml")
    ap.add_argument("--static", type=Path, help="source dir for static mode (no coverage report)")
    ap.add_argument("--tests", type=Path, default=Path("tests"), help="tests dir for static mode")
    ap.add_argument("--root", type=Path, default=Path("."), help="repo root (paths in reports are resolved against it)")
    ap.add_argument("--since", default="6 months ago", help="git churn window")
    ap.add_argument("--include"), ap.add_argument("--exclude")
    ap.add_argument("--min-lines", type=int, default=3)
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = a.root.resolve()
    if not a.coverage and not a.static:
        ap.error("give --coverage <report> or --static <src dir>")

    churn = git_churn(root, a.since)
    if a.coverage:
        fmt, cov = load_coverage(a.coverage)
        fns = build(root, cov, a.include, a.exclude, a.min_lines)
        tot = sum(len(d["executed"] | d["missing"]) for d in cov.values())
        miss = sum(len(d["missing"]) for d in cov.values())
        summary = {"format": fmt, "files": len(cov), "line_coverage": round(100 * (1 - miss / tot), 1) if tot else None}
    else:
        fmt = "static"
        fns = static_mode(a.static.resolve(), a.tests.resolve(), root, a.min_lines)
        summary = {"format": "static (functions whose name no test file mentions)", "files": None, "line_coverage": None}
    score(fns, churn)
    ranked = sorted([f for f in fns if f.score > 0], key=lambda f: -f.score)
    fully_uncalled = [f for f in ranked if f.called is False or f.lines_missed == f.lines_total]
    summary.update({"functions_analysed": len(fns), "with_gaps": len(ranked), "never_executed": len(fully_uncalled),
                    "churn_from_git": bool(churn)})

    if a.json:
        print(json.dumps({"summary": summary, "top": [
            {**{k: v for k, v in asdict(f).items() if k != "missed_lines"}, "coverage_pct": f.cov,
             "missed_ranges": ranges(f.missed_lines)} for f in ranked[: a.top]]}, indent=2))
        return 0
    print("== Test gaps, ranked by risk ==")
    print("  " + "   ".join(f"{k}: {v}" for k, v in summary.items() if v is not None))
    print(f"\n{'#':>3} {'score':>6}  {'cov%':>5} {'miss':>4} {'br':>3} {'cx':>3} {'chg':>3}  function  (file:lines)  risk words")
    for i, f in enumerate(ranked[: a.top], 1):
        flag = " NEVER RUN" if (f.called is False or f.lines_missed == f.lines_total) and fmt != "static" else ""
        print(f"{i:>3} {f.score:>6}  {f.cov:>5} {f.lines_missed:>4} {f.branches_missed:>3} {f.complexity:>3} {f.churn:>3}  "
              f"{f.name}  ({f.file}:{f.start}-{f.end}){flag}  {','.join(f.risk_words)}")
        if f.missed_lines and fmt != "static":
            print(f"{'':>13}untested lines: {ranges(f.missed_lines)}")
    print("\ncov% = line coverage inside the function, miss = uncovered lines, br = uncovered branches, "
          "cx = complexity, chg = commits touching the file in the churn window.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
