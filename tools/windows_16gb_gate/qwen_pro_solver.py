"""Zero-oracle Verify-and-Repair + CodeT/MBR-Exec solver for local Qwen4 on Basalt 0.10.0.

Design principles (from multi-model engineering council):
- NO ungrounded LLM prose judging (Qwen4-35B-A3B is near-chance as a standalone code critic).
- NO hidden/oracle test peeking: only static AST/contract analysis, prompt-visible examples,
  and self-generated inputs-only adversarial boundary probes.
- NO explicit `seed` (Basalt disables `draw_drafts` when seeded, slowing DFlash 2 decode).
- NO repetition/presence penalties or `logit_bias` (disables Basalt's fast screened head).
- Sequential execution (`max-running=1` friendly) with timeout-bounded subprocess isolation.
"""
from __future__ import annotations

import argparse
import ast
import builtins
import collections
from dataclasses import dataclass, field
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

BUILTIN_NAMES = frozenset(dir(builtins)) | frozenset(
    {"__name__", "__file__", "__doc__", "__package__", "__spec__", "__build_class__"}
)
FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)[ \t]*\r?\n(.*?)```", re.S)
THINK_RE = re.compile(r"<think>(.*?)</think>\s*", re.S)
JSON_OBJ_RE = re.compile(r"\{.*\}", re.S)
JSON_ARR_RE = re.compile(r"\[.*\]", re.S)


@dataclass
class GateResult:
    ok: bool
    language: str
    code: str
    fence_count: int
    errors: list[str] = field(default_factory=list)
    undefined_names: list[str] = field(default_factory=list)
    contract_issues: list[str] = field(default_factory=list)
    visible_passed: int = 0
    visible_total: int = 0
    visible_error: str = ""

    @property
    def has_visible(self) -> bool:
        return self.visible_total > 0

    @property
    def summary_error(self) -> str:
        parts = list(self.errors)
        if self.undefined_names:
            parts.append("Undefined symbols: " + "; ".join(self.undefined_names[:6]))
        if self.contract_issues:
            parts.append("API contract issues: " + "; ".join(self.contract_issues[:6]))
        if self.visible_error:
            parts.append("Visible check failed: " + self.visible_error[:400])
        return "\n".join(parts)


@dataclass
class Candidate:
    label: str
    raw_content: str
    code: str
    gate: GateResult
    reasoning_tokens: int = 0
    completion_tokens: int = 0
    mean_logprob: float | None = None
    min_logprob: float | None = None
    probe_outputs: tuple[tuple[bool, str], ...] = ()
    crashes: int = 0
    hard_crashes: int = 0
    cluster_size: int = 1


HARD_CRASH_NAMES = frozenset(
    {
        "TIMEOUT",
        "CRASH",
        "BADOUT",
        "NameError",
        "ReferenceError",
        "SyntaxError",
        "UnboundLocalError",
        "RecursionError",
    }
)
JS_VISIBLE_CHECK_RE = re.compile(
    r"(?m)^(?:Failing test|Example|Test):\s*([A-Za-z_$][\w$]*\([^\n]+?\))\s+(?:should return|returns)\s+([^\n]+?)\.(?=\s+[A-Z]|\s*$)"
)
JS_WEB_GLOBALS_SNIPPET = (
    "for (const k of ['URL','URLSearchParams','TextEncoder','TextDecoder','structuredClone',"
    "'atob','btoa','crypto','performance','AbortController','AbortSignal','Event','EventTarget','Blob']) {"
    " if (typeof globalThis[k] !== 'undefined') sandbox[k] = globalThis[k]; }\n"
)


def strip_thinking(text: str) -> str:
    return THINK_RE.sub("", text or "").strip()


def extract_code(text: str, *, expect_single_block: bool = True, language: str = "python") -> tuple[str, int, str]:
    """Extract fenced code block(s). Returns (code, fence_count, error)."""
    cleaned = strip_thinking(text)
    fences = list(FENCE_RE.finditer(cleaned))
    if not fences:
        return cleaned, 0, ""
    if expect_single_block and len(fences) > 1:
        # Keep the first substantial block for repair context, but report multi-fence error.
        code = fences[0].group(2).strip()
        return code, len(fences), f"Expected exactly 1 code block, got {len(fences)} fenced blocks"
    chosen = fences[0]
    if len(fences) > 1:
        lang_l = language.lower()
        for m in fences:
            tag = (m.group(1) or "").lower()
            if lang_l in ("python", "py") and tag in ("python", "python3", "py"):
                chosen = m
                break
            if lang_l in ("javascript", "js") and tag in ("javascript", "js", "mjs", "cjs"):
                chosen = m
                break
    return chosen.group(2).strip(), len(fences), ""


class _Scope:
    def __init__(self, kind: str, parent: _Scope | None = None):
        self.kind = kind  # "module" | "class" | "func" | "comp"
        self.parent = parent
        self.defined: set[str] = set()
        self.globals: set[str] = set()
        self.nonlocals: set[str] = set()
        self.children: dict[int, _Scope] = {}

    def is_bound(self, name: str, *, from_nested_func: bool = False) -> bool:
        cur: _Scope | None = self
        crossed_func = from_nested_func
        while cur is not None:
            if cur.kind == "class" and crossed_func:
                cur = cur.parent
                continue
            if name in cur.defined:
                return True
            if cur.kind in ("func", "comp"):
                crossed_func = True
            cur = cur.parent
        return name in BUILTIN_NAMES


def _bind_target(node: ast.AST, scope: _Scope) -> None:
    if isinstance(node, ast.Name):
        scope.defined.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            _bind_target(elt, scope)
    elif isinstance(node, ast.Starred):
        _bind_target(node.value, scope)


def _bind_pattern(pattern: ast.AST, scope: _Scope) -> None:
    if isinstance(pattern, ast.MatchAs):
        if pattern.name:
            scope.defined.add(pattern.name)
        if pattern.pattern is not None:
            _bind_pattern(pattern.pattern, scope)
    elif isinstance(pattern, ast.MatchStar):
        if pattern.name:
            scope.defined.add(pattern.name)
    elif isinstance(pattern, ast.MatchMapping):
        for p in pattern.patterns:
            _bind_pattern(p, scope)
        if pattern.rest:
            scope.defined.add(pattern.rest)
    elif isinstance(pattern, ast.MatchSequence):
        for p in pattern.patterns:
            _bind_pattern(p, scope)
    elif isinstance(pattern, ast.MatchClass):
        for p in pattern.patterns:
            _bind_pattern(p, scope)
        for p in pattern.kwd_patterns:
            _bind_pattern(p, scope)
    elif isinstance(pattern, ast.MatchOr):
        for p in pattern.patterns:
            _bind_pattern(p, scope)


def _collect_type_params(node: ast.AST, scope: _Scope) -> None:
    for tp in getattr(node, "type_params", ()) or ():
        name = getattr(tp, "name", None)
        if isinstance(name, str):
            scope.defined.add(name)


def _collect_defs_in_block(stmts: list[ast.stmt], scope: _Scope) -> None:
    for stmt in stmts:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                scope.defined.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name != "*":
                    scope.defined.add(alias.asname or alias.name)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope.defined.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                _bind_target(t, scope)
        elif isinstance(stmt, ast.AnnAssign):
            _bind_target(stmt.target, scope)
        elif isinstance(stmt, ast.AugAssign):
            _bind_target(stmt.target, scope)
        elif isinstance(stmt, ast.Global):
            scope.globals.update(stmt.names)
        elif isinstance(stmt, ast.Nonlocal):
            scope.nonlocals.update(stmt.names)
        elif isinstance(stmt, ast.TypeAlias):
            _bind_target(stmt.name, scope)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            _bind_target(stmt.target, scope)
            _collect_defs_in_block(stmt.body, scope)
            _collect_defs_in_block(stmt.orelse, scope)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                if item.optional_vars is not None:
                    _bind_target(item.optional_vars, scope)
            _collect_defs_in_block(stmt.body, scope)
        elif isinstance(stmt, ast.If):
            _collect_defs_in_block(stmt.body, scope)
            _collect_defs_in_block(stmt.orelse, scope)
        elif isinstance(stmt, ast.While):
            _collect_defs_in_block(stmt.body, scope)
            _collect_defs_in_block(stmt.orelse, scope)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            _collect_defs_in_block(stmt.body, scope)
            for h in stmt.handlers:
                if h.name:
                    scope.defined.add(h.name)
                _collect_defs_in_block(h.body, scope)
            _collect_defs_in_block(stmt.orelse, scope)
            _collect_defs_in_block(stmt.finalbody, scope)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                _bind_pattern(case.pattern, scope)
                _collect_defs_in_block(case.body, scope)
        # Also bind walrus expressions inside statements without descending into new scopes.
        _collect_walrus(stmt, scope)


def _collect_walrus(node: ast.AST, scope: _Scope) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
        return
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.NamedExpr):
            _bind_target(child.target, scope)
        _collect_walrus(child, scope)


def _has_future_annotations(tree: ast.Module) -> bool:
    for stmt in tree.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            continue
        if isinstance(stmt, ast.ImportFrom):
            if stmt.module == "__future__" and any(a.name == "annotations" for a in stmt.names):
                return True
            continue
        break
    return False


def _has_star_import(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree))


def check_python_undefined_names(code: str, *, predefined_names: frozenset[str] | set[str] | None = None) -> list[str]:
    """Scope-aware static analyzer catching undefined identifiers and unimported annotations."""
    tree = ast.parse(code)
    if _has_star_import(tree):
        return []
    future_ann = _has_future_annotations(tree)
    issues: list[str] = []
    seen: set[tuple[str, int]] = set()

    def report(name: str, lineno: int) -> None:
        key = (name, lineno)
        if key not in seen:
            seen.add(key)
            issues.append(f"undefined name '{name}' at line {lineno}")

    def check_expr(node: ast.AST | None, scope: _Scope, *, is_nested_func: bool = False) -> None:
        if node is None:
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if not scope.is_bound(node.id, from_nested_func=is_nested_func):
                report(node.id, getattr(node, "lineno", 0))
            return
        if isinstance(node, ast.Lambda):
            for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                check_expr(d, scope, is_nested_func=is_nested_func)
            lam_scope = _Scope("func", scope)
            for a in (
                list(node.args.posonlyargs)
                + list(node.args.args)
                + list(node.args.kwonlyargs)
                + ([node.args.vararg] if node.args.vararg else [])
                + ([node.args.kwarg] if node.args.kwarg else [])
            ):
                lam_scope.defined.add(a.arg)
            check_expr(node.body, lam_scope, is_nested_func=True)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            cur = scope
            for idx, gen in enumerate(node.generators):
                # Outermost iterable runs in enclosing scope; subsequent iterables run in comp scope.
                check_expr(gen.iter, cur, is_nested_func=is_nested_func if idx == 0 else True)
                if idx == 0:
                    cur = _Scope("comp", scope)
                _bind_target(gen.target, cur)
                for cond in gen.ifs:
                    check_expr(cond, cur, is_nested_func=True)
            if isinstance(node, ast.DictComp):
                check_expr(node.key, cur, is_nested_func=True)
                check_expr(node.value, cur, is_nested_func=True)
            else:
                check_expr(node.elt, cur, is_nested_func=True)
            return
        if isinstance(node, ast.NamedExpr):
            check_expr(node.value, scope, is_nested_func=is_nested_func)
            return
        for child in ast.iter_child_nodes(node):
            check_expr(child, scope, is_nested_func=is_nested_func)

    def check_block(stmts: list[ast.stmt], scope: _Scope, *, is_nested_func: bool = False) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Pass, ast.Break, ast.Continue)):
                continue
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in stmt.decorator_list:
                    check_expr(dec, scope, is_nested_func=is_nested_func)
                for d in list(stmt.args.defaults) + [x for x in stmt.args.kw_defaults if x is not None]:
                    check_expr(d, scope, is_nested_func=is_nested_func)
                fscope = _Scope("func", scope)
                _collect_type_params(stmt, fscope)
                all_args = (
                    list(stmt.args.posonlyargs)
                    + list(stmt.args.args)
                    + list(stmt.args.kwonlyargs)
                    + ([stmt.args.vararg] if stmt.args.vararg else [])
                    + ([stmt.args.kwarg] if stmt.args.kwarg else [])
                )
                for a in all_args:
                    fscope.defined.add(a.arg)
                    if not future_ann and a.annotation is not None:
                        check_expr(a.annotation, fscope if getattr(stmt, "type_params", ()) else scope, is_nested_func=is_nested_func)
                if not future_ann and stmt.returns is not None:
                    check_expr(stmt.returns, fscope if getattr(stmt, "type_params", ()) else scope, is_nested_func=is_nested_func)
                _collect_defs_in_block(stmt.body, fscope)
                check_block(stmt.body, fscope, is_nested_func=True)
            elif isinstance(stmt, ast.ClassDef):
                for dec in stmt.decorator_list:
                    check_expr(dec, scope, is_nested_func=is_nested_func)
                for base in stmt.bases:
                    check_expr(base, scope, is_nested_func=is_nested_func)
                for kw in stmt.keywords:
                    check_expr(kw.value, scope, is_nested_func=is_nested_func)
                cscope = _Scope("class", scope)
                _collect_type_params(stmt, cscope)
                _collect_defs_in_block(stmt.body, cscope)
                check_block(stmt.body, cscope, is_nested_func=False)
            elif isinstance(stmt, ast.AnnAssign):
                if not future_ann:
                    check_expr(stmt.annotation, scope, is_nested_func=is_nested_func)
                if stmt.value is not None:
                    check_expr(stmt.value, scope, is_nested_func=is_nested_func)
                if isinstance(stmt.target, (ast.Subscript, ast.Attribute)):
                    check_expr(stmt.target, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, ast.Assign):
                check_expr(stmt.value, scope, is_nested_func=is_nested_func)
                for t in stmt.targets:
                    if isinstance(t, (ast.Subscript, ast.Attribute)):
                        check_expr(t, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                check_expr(stmt.iter, scope, is_nested_func=is_nested_func)
                check_block(stmt.body, scope, is_nested_func=is_nested_func)
                check_block(stmt.orelse, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    check_expr(item.context_expr, scope, is_nested_func=is_nested_func)
                check_block(stmt.body, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, ast.If):
                check_expr(stmt.test, scope, is_nested_func=is_nested_func)
                check_block(stmt.body, scope, is_nested_func=is_nested_func)
                check_block(stmt.orelse, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, ast.While):
                check_expr(stmt.test, scope, is_nested_func=is_nested_func)
                check_block(stmt.body, scope, is_nested_func=is_nested_func)
                check_block(stmt.orelse, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, (ast.Try, ast.TryStar)):
                check_block(stmt.body, scope, is_nested_func=is_nested_func)
                for h in stmt.handlers:
                    check_expr(h.type, scope, is_nested_func=is_nested_func)
                    check_block(h.body, scope, is_nested_func=is_nested_func)
                check_block(stmt.orelse, scope, is_nested_func=is_nested_func)
                check_block(stmt.finalbody, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, ast.Match):
                check_expr(stmt.subject, scope, is_nested_func=is_nested_func)
                for case in stmt.cases:
                    check_expr(case.guard, scope, is_nested_func=is_nested_func)
                    check_block(case.body, scope, is_nested_func=is_nested_func)
            elif isinstance(stmt, ast.TypeAlias):
                continue
            else:
                for child in ast.iter_child_nodes(stmt):
                    check_expr(child, scope, is_nested_func=is_nested_func)

    mod_scope = _Scope("module")
    if predefined_names:
        mod_scope.defined.update(predefined_names)
    _collect_defs_in_block(tree.body, mod_scope)
    check_block(tree.body, mod_scope, is_nested_func=False)
    return issues


def collect_top_level_names(code: str) -> set[str]:
    """Collect module-level defined and imported names from ambient prompt code."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()
    scope = _Scope("module")
    _collect_defs_in_block(tree.body, scope)
    return scope.defined


def infer_prompt_context(user_text: str, language: str = "auto") -> tuple[str, str, str | None, bool]:
    """Infer (language, ambient_code, source_context, single_unit) strictly from prompt text."""
    fences = list(FENCE_RE.finditer(user_text or ""))
    lang = (language or "auto").lower()
    if lang == "auto":
        tags = {(m.group(1) or "").lower() for m in fences}
        if tags & {"js", "javascript", "mjs", "cjs", "node"}:
            lang = "javascript"
        elif re.search(r"\b(?:javascript|ecmascript|node\.js|return only the js)\b", user_text or "", re.I):
            if not (tags & {"py", "python", "python3"}):
                lang = "javascript"
            else:
                lang = "python"
        elif (tags & {"html", "htm", "css", "sql", "json", "bash", "sh"}) and not (tags & {"py", "python", "python3"}):
            lang = "other"
        elif re.search(r"\b(?:html document|<!doctype html)\b", user_text or "", re.I) and not (tags & {"py", "python", "python3"}):
            lang = "other"
        else:
            lang = "python"
    if lang == "py":
        lang = "python"
    elif lang == "js":
        lang = "javascript"

    ambient_code = ""
    source_context: str | None = None
    single_unit = False
    if lang == "python":
        py_blocks = [
            m.group(2).strip()
            for m in fences
            if (m.group(1) or "").lower() in ("", "py", "python", "python3")
        ]
        if len(py_blocks) >= 2:
            if re.search(r"(?:Available definitions|already loaded)", user_text or "", re.I):
                ambient_code = "\n\n".join(py_blocks[:-1])
                source_context = py_blocks[-1]
        elif len(py_blocks) == 1 and re.search(r"(?:Current unit|Repair the Python|complete replacement for)", user_text or "", re.I):
            source_context = py_blocks[0]
        if source_context and re.search(r"(?:complete replacement for|single (?:function|class)|entire function or class)", user_text or "", re.I):
            single_unit = True
    return lang, ambient_code, source_context, single_unit


def _public_api(code: str) -> tuple[dict[str, set[str]], set[str]]:
    tree = ast.parse(code)
    classes: dict[str, set[str]] = {}
    funcs: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            classes[node.name] = {
                n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")
            }
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            funcs.add(node.name)
    return classes, funcs


def check_python_api_contract(
    original_code: str, candidate_code: str, *, single_unit: bool = False
) -> list[str]:
    """Compare original vs edited Python AST to catch dropped symbols, parallel invented methods, or extra units."""
    issues: list[str] = []
    try:
        orig_cls, orig_fn = _public_api(original_code)
        cand_cls, cand_fn = _public_api(candidate_code)
    except SyntaxError:
        return issues
    for fn in sorted(orig_fn - cand_fn):
        issues.append(f"missing original public function '{fn}'")
    for cls, methods in sorted(orig_cls.items()):
        if cls not in cand_cls:
            issues.append(f"missing original public class '{cls}'")
            continue
        missing = sorted(methods - cand_cls[cls])
        if missing:
            issues.append(f"class '{cls}' dropped public method(s): {', '.join(missing)}")
        added = sorted(cand_cls[cls] - methods)
        if added and len(orig_cls) == 1:
            # Flag when a new public method was added while every original method AST stayed identical.
            orig_t = ast.parse(original_code)
            cand_t = ast.parse(candidate_code)
            oc = next((n for n in orig_t.body if isinstance(n, ast.ClassDef) and n.name == cls), None)
            cc = next((n for n in cand_t.body if isinstance(n, ast.ClassDef) and n.name == cls), None)
            if oc and cc:
                om = {n.name: ast.dump(n) for n in oc.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
                cm = {n.name: ast.dump(n) for n in cc.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
                if methods and all(om.get(m) == cm.get(m) for m in methods):
                    issues.append(
                        f"class '{cls}' added new method(s) {added} without modifying existing method(s) {sorted(methods)}"
                    )
    if single_unit and (len(orig_cls) + len(orig_fn) == 1):
        extra_cls = sorted(cand_cls.keys() - orig_cls.keys())
        extra_fn = sorted(cand_fn - orig_fn)
        if extra_cls or extra_fn:
            issues.append(f"unexpected extra top-level definition(s): {extra_cls + extra_fn}")
    return issues


def check_js_syntax(code: str, timeout_s: float = 5.0) -> list[str]:
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8") as f:
        f.write(code)
        path = f.name
    try:
        r = subprocess.run(
            ["node", "--check", path],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            encoding="utf-8",
            errors="replace",
        )
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "syntax error").strip().splitlines()
            return ["JS syntax error: " + " | ".join(err[:3])]
        return []
    except FileNotFoundError:
        return []
    except subprocess.TimeoutExpired:
        return ["JS syntax check timed out"]
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _has_bare_top_level_assert(code: str) -> bool:
    tree = ast.parse(code)
    return any(isinstance(stmt, ast.Assert) for stmt in tree.body)


def extract_visible_checks_from_prompt(prompt: str) -> list[str]:
    """Extract explicit unindented prompt-visible assert lines outside code fences."""
    checks: list[str] = []
    in_fence = False
    for line in (prompt or "").splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("assert ") and len(line.strip()) <= 400:
            s = line.strip()
            try:
                ast.parse(s)
            except SyntaxError:
                continue
            checks.append(s)
    return checks


def extract_visible_js_checks_from_prompt(prompt: str) -> list[tuple[str, str]]:
    """Extract explicit JS example return assertions outside code fences."""
    stripped = FENCE_RE.sub("", prompt or "")
    checks: list[tuple[str, str]] = []
    for m in JS_VISIBLE_CHECK_RE.finditer(stripped):
        call_expr = m.group(1).strip()
        exp_expr = m.group(2).strip()
        if call_expr and exp_expr and len(call_expr) <= 400 and len(exp_expr) <= 400:
            checks.append((call_expr, exp_expr))
    return checks


def _run_python_subprocess(script: str, timeout_s: float = 5.0) -> tuple[int, str, str]:
    with tempfile.TemporaryDirectory(prefix="qwen_pro_") as td:
        p = os.path.join(td, "run.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write(script)
        env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TEMP": td,
            "TMP": td,
        }
        try:
            r = subprocess.run(
                [sys.executable, "-I", "-S", p] if False else [sys.executable, "-I", p],
                cwd=td,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                encoding="utf-8",
                errors="replace",
            )
            return r.returncode, r.stdout, r.stderr
        except subprocess.TimeoutExpired:
            return 124, "", "timeout"


def run_visible_python_checks(
    code: str, checks: list[str], *, ambient_code: str = "", timeout_s: float = 5.0
) -> tuple[int, int, str]:
    if not checks:
        return 0, 0, ""
    full_code = (ambient_code.strip() + "\n\n" + code) if ambient_code.strip() else code
    harness = (
        "import json, sys, traceback\n"
        f"CODE = {full_code!r}\n"
        f"CHECKS = {checks!r}\n"
        "ns = {'__name__': 'candidate'}\n"
        "try:\n"
        "    exec(compile(CODE, '<candidate>', 'exec'), ns)\n"
        "except BaseException as exc:\n"
        "    print(json.dumps({'load_error': f'{type(exc).__name__}: {exc}'}))\n"
        "    sys.exit(0)\n"
        "results = []\n"
        "for idx, chk in enumerate(CHECKS):\n"
        "    try:\n"
        "        exec(chk, ns)\n"
        "        results.append({'ok': True})\n"
        "    except BaseException as exc:\n"
        "        results.append({'ok': False, 'error': f'{type(exc).__name__}: {exc}', 'check': chk})\n"
        "print(json.dumps({'results': results}))\n"
    )
    rc, out, err = _run_python_subprocess(harness, timeout_s=timeout_s)
    if rc != 0:
        return 0, len(checks), f"subprocess exit {rc}: {(err or out).strip()[:300]}"
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except Exception:
        return 0, len(checks), f"unparseable check output: {out.strip()[:200]}"
    if "load_error" in data:
        return 0, len(checks), f"module load failed: {data['load_error']}"
    res = data["results"]
    passed = sum(1 for x in res if x["ok"])
    first_err = next((f"{x['error']} on `{x['check']}`" for x in res if not x["ok"]), "")
    return passed, len(checks), first_err


def run_visible_js_checks(
    code: str, checks: list[tuple[str, str]], timeout_s: float = 5.0
) -> tuple[int, int, str]:
    """Run prompt-visible JS call/expected-return checks in an isolated Node vm context."""
    if not checks:
        return 0, 0, ""
    clean = _strip_js_exports(code)
    runner = (
        "const vm = require('vm');\n"
        "const util = require('util');\n"
        f"const CODE = {json.dumps(clean)};\n"
        f"const CHECKS = {json.dumps([list(c) for c in checks])};\n"
        "const valid = [];\n"
        "for (const [callExpr, expExpr] of CHECKS) {\n"
        "  try {\n"
        "    new vm.Script('(' + callExpr + ')');\n"
        "    new vm.Script('(' + expExpr + ')');\n"
        "    valid.push([callExpr, expExpr]);\n"
        "  } catch {}\n"
        "}\n"
        "if (valid.length === 0) {\n"
        "  process.stdout.write(JSON.stringify({ skip: true }));\n"
        "  process.exit(0);\n"
        "}\n"
        "const sandbox = { console: { log() {}, warn() {}, error() {} }, Math, JSON, Array, Object, String, Number, Boolean, Set, Map, RegExp, Date, Error, TypeError, RangeError, Symbol, BigInt, parseInt, parseFloat, isNaN, isFinite };\n"
        + JS_WEB_GLOBALS_SNIPPET
        + "const ctx = vm.createContext(sandbox);\n"
        "try {\n"
        "  vm.runInContext(CODE, ctx, { timeout: 1500 });\n"
        "} catch (e) {\n"
        "  process.stdout.write(JSON.stringify({ load_error: ((e && e.name) || 'Error') + ': ' + ((e && e.message) || e) }));\n"
        "  process.exit(0);\n"
        "}\n"
        "const results = [];\n"
        "for (const [callExpr, expExpr] of valid) {\n"
        "  try {\n"
        "    const actual = vm.runInContext('(' + callExpr + ')', ctx, { timeout: 1500 });\n"
        "    const expected = vm.runInContext('(' + expExpr + ')', ctx, { timeout: 1500 });\n"
        "    const norm = (v) => { try { return JSON.parse(JSON.stringify(v)); } catch { return v; } };\n"
        "    const ok = util.isDeepStrictEqual(norm(actual), norm(expected));\n"
        "    if (ok) {\n"
        "      results.push({ ok: true });\n"
        "    } else {\n"
        "      let aStr, eStr;\n"
        "      try { aStr = JSON.stringify(actual); } catch { aStr = String(actual); }\n"
        "      try { eStr = JSON.stringify(expected); } catch { eStr = String(expected); }\n"
        "      results.push({ ok: false, check: callExpr, error: `got ${String(aStr).slice(0, 120)}, expected ${String(eStr).slice(0, 120)}` });\n"
        "    }\n"
        "  } catch (e) {\n"
        "    results.push({ ok: false, check: callExpr, error: ((e && e.name) || 'Error') + ': ' + ((e && e.message) || e) });\n"
        "  }\n"
        "}\n"
        "process.stdout.write(JSON.stringify({ results }));\n"
    )
    with tempfile.TemporaryDirectory(prefix="qwen_pro_jsv_") as td:
        p = os.path.join(td, "vis.cjs")
        with open(p, "w", encoding="utf-8") as f:
            f.write(runner)
        try:
            r = subprocess.run(
                ["node", p],
                cwd=td,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                encoding="utf-8",
                errors="replace",
            )
            if r.returncode != 0:
                return 0, len(checks), f"node exit {r.returncode}: {(r.stderr or r.stdout).strip()[:200]}"
            data = json.loads((r.stdout or "").strip().splitlines()[-1])
        except FileNotFoundError:
            return 0, 0, ""
        except subprocess.TimeoutExpired:
            return 0, len(checks), "JS visible check timed out"
        except Exception:
            return 0, len(checks), f"unparseable JS check output: {(r.stdout or '').strip()[:200]}"
    if data.get("skip"):
        return 0, 0, ""
    if "load_error" in data:
        return 0, len(checks), f"module load failed: {data['load_error']}"
    res = data["results"]
    passed = sum(1 for x in res if x["ok"])
    first_err = next((f"{x['error']} on `{x['check']}`" for x in res if not x["ok"]), "")
    return passed, len(res), first_err


def run_deterministic_gate(
    raw_content: str,
    *,
    language: str = "python",
    expect_single_block: bool = True,
    source_context: str | None = None,
    ambient_code: str = "",
    predefined_names: set[str] | frozenset[str] | None = None,
    single_unit: bool = False,
    visible_checks: list[str] | None = None,
    visible_js_checks: list[tuple[str, str]] | None = None,
    forbid_top_level_assert: bool = False,
    timeout_s: float = 5.0,
) -> GateResult:
    code, fence_count, fence_err = extract_code(raw_content, expect_single_block=expect_single_block, language=language)
    res = GateResult(ok=True, language=language, code=code, fence_count=fence_count)
    if fence_err:
        res.errors.append(fence_err)
    if not code.strip():
        res.errors.append("empty code output")
        res.ok = False
        return res

    lang = language.lower()
    if lang in ("python", "py"):
        try:
            ast.parse(code)
        except SyntaxError as e:
            res.errors.append(f"SyntaxError: {e.msg} at line {e.lineno}")
            res.ok = False
            return res
        if forbid_top_level_assert and _has_bare_top_level_assert(code):
            res.errors.append("bare top-level assert outside if __name__ == '__main__':")
        elif source_context and not _has_bare_top_level_assert(source_context) and _has_bare_top_level_assert(code):
            res.errors.append("added bare top-level assert to library module")
        names = set(predefined_names or ())
        if ambient_code:
            names.update(collect_top_level_names(ambient_code))
        res.undefined_names = check_python_undefined_names(code, predefined_names=names)
        if source_context:
            res.contract_issues = check_python_api_contract(source_context, code, single_unit=single_unit)
        if visible_checks:
            passed, total, verr = run_visible_python_checks(
                code, visible_checks, ambient_code=ambient_code, timeout_s=timeout_s
            )
            res.visible_passed, res.visible_total, res.visible_error = passed, total, verr
    elif lang in ("javascript", "js"):
        js_errs = check_js_syntax(code, timeout_s=timeout_s)
        res.errors.extend(js_errs)
        if not js_errs and visible_js_checks:
            passed, total, verr = run_visible_js_checks(code, visible_js_checks, timeout_s=timeout_s)
            res.visible_passed, res.visible_total, res.visible_error = passed, total, verr

    res.ok = not (res.errors or res.undefined_names or res.contract_issues or res.visible_error)
    return res


def _count_probe_crashes(sigs: tuple[tuple[bool, str], ...]) -> tuple[int, int]:
    crashes = 0
    hard = 0
    for ok, val in sigs:
        if not ok:
            crashes += 1
            if val.startswith("LOAD:") or val in HARD_CRASH_NAMES:
                hard += 1
    return crashes, hard


def run_python_probes(
    code: str, probes: list[str], *, ambient_code: str = "", timeout_s: float = 5.0
) -> tuple[tuple[tuple[bool, str], ...], int, int]:
    """Execute self-generated inputs-only Python probe expressions against candidate code."""
    if not probes:
        return (), 0, 0
    full_code = (ambient_code.strip() + "\n\n" + code) if ambient_code.strip() else code
    harness = (
        "import json\n"
        f"CODE = {full_code!r}\n"
        f"PROBES = {probes!r}\n"
        "ns = {'__name__': 'candidate'}\n"
        "try:\n"
        "    exec(compile(CODE, '<candidate>', 'exec'), ns)\n"
        "except BaseException as exc:\n"
        "    print(json.dumps([[False, f'LOAD:{type(exc).__name__}'] for _ in PROBES]))\n"
        "    raise SystemExit(0)\n"
        "out = []\n"
        "for expr in PROBES:\n"
        "    try:\n"
        "        val = eval(expr, ns)\n"
        "        if hasattr(val, '__iter__') and not isinstance(val, (str, bytes, list, tuple, dict, set)):\n"
        "            val = list(val)[:64]\n"
        "        out.append([True, repr(val)[:240]])\n"
        "    except BaseException as exc:\n"
        "        out.append([False, type(exc).__name__])\n"
        "print(json.dumps(out))\n"
    )
    rc, stdout, _ = _run_python_subprocess(harness, timeout_s=timeout_s)
    if rc != 0:
        tag = "TIMEOUT" if rc == 124 else "CRASH"
        sigs = tuple((False, tag) for _ in probes)
        return sigs, len(probes), len(probes)
    try:
        rows = json.loads(stdout.strip().splitlines()[-1])
        sigs = tuple((bool(ok), str(val)) for ok, val in rows)
        crashes, hard = _count_probe_crashes(sigs)
        return sigs, crashes, hard
    except Exception:
        sigs = tuple((False, "BADOUT") for _ in probes)
        return sigs, len(probes), len(probes)


def _strip_js_exports(code: str) -> str:
    s = re.sub(r"(?m)^\s*export\s+default\s+(?=(?:async\s+)?(?:function|class)\b)", "", code)
    s = re.sub(r"(?m)^\s*export\s+(?=(?:async\s+)?(?:function|class|const|let|var)\b)", "", s)
    s = re.sub(r"(?m)^\s*export\s*\{[^}]*\}\s*;?\s*$", "", s)
    s = re.sub(r"(?m)^\s*module\.exports\s*=.*$", "", s)
    return s


def run_js_probes(
    code: str, probes: list[str], timeout_s: float = 5.0
) -> tuple[tuple[tuple[bool, str], ...], int, int]:
    """Execute self-generated inputs-only JavaScript probe expressions inside an isolated vm context."""
    if not probes:
        return (), 0, 0
    clean = _strip_js_exports(code)
    runner = (
        "const vm = require('vm');\n"
        f"const CODE = {json.dumps(clean)};\n"
        f"const PROBES = {json.dumps(probes)};\n"
        "const sandbox = { console: { log() {}, warn() {}, error() {} }, Math, JSON, Array, Object, String, Number, Boolean, Set, Map, RegExp, Date, Error, TypeError, RangeError, Symbol, BigInt, parseInt, parseFloat, isNaN, isFinite };\n"
        + JS_WEB_GLOBALS_SNIPPET
        + "const ctx = vm.createContext(sandbox);\n"
        "try {\n"
        "  vm.runInContext(CODE, ctx, { timeout: 1500 });\n"
        "} catch (e) {\n"
        "  process.stdout.write(JSON.stringify(PROBES.map(() => [false, 'LOAD:' + ((e && e.name) || 'Error')])));\n"
        "  process.exit(0);\n"
        "}\n"
        "const out = [];\n"
        "for (const expr of PROBES) {\n"
        "  try {\n"
        "    const val = vm.runInContext('(' + expr + ')', ctx, { timeout: 1500 });\n"
        "    let s;\n"
        "    try { s = JSON.stringify(val); } catch { s = String(val); }\n"
        "    if (s === undefined) s = String(val);\n"
        "    out.push([true, String(s).slice(0, 240)]);\n"
        "  } catch (e) {\n"
        "    out.push([false, (e && e.name) || 'Error']);\n"
        "  }\n"
        "}\n"
        "process.stdout.write(JSON.stringify(out));\n"
    )
    with tempfile.TemporaryDirectory(prefix="qwen_pro_js_") as td:
        p = os.path.join(td, "probe.cjs")
        with open(p, "w", encoding="utf-8") as f:
            f.write(runner)
        try:
            r = subprocess.run(
                ["node", p],
                cwd=td,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                encoding="utf-8",
                errors="replace",
            )
            if r.returncode != 0:
                sigs = tuple((False, "CRASH") for _ in probes)
                return sigs, len(probes), len(probes)
            rows = json.loads((r.stdout or "").strip().splitlines()[-1])
            sigs = tuple((bool(ok), str(val)) for ok, val in rows)
            crashes, hard = _count_probe_crashes(sigs)
            return sigs, crashes, hard
        except FileNotFoundError:
            return (), 0, 0
        except subprocess.TimeoutExpired:
            sigs = tuple((False, "TIMEOUT") for _ in probes)
            return sigs, len(probes), len(probes)
        except Exception:
            sigs = tuple((False, "BADOUT") for _ in probes)
            return sigs, len(probes), len(probes)


def select_mbr_candidate(candidates: list[Candidate]) -> Candidate:
    """Rank candidates by gate pass, hard-crash freedom, MBR-exec consensus cluster size, logprob, and length."""
    valid = [c for c in candidates if c.gate.ok]
    pool = valid if valid else candidates
    sig_counts = collections.Counter(c.probe_outputs for c in pool if c.probe_outputs)
    for c in pool:
        c.cluster_size = sig_counts[c.probe_outputs] if c.probe_outputs else 1

    def sort_key(c: Candidate) -> tuple:
        lp = c.mean_logprob if c.mean_logprob is not None else -99.0
        return (
            1 if c.gate.ok else 0,
            c.gate.visible_passed,
            -c.hard_crashes,
            c.cluster_size,
            -c.crashes,
            lp,
            -len(c.code),
        )

    return max(pool, key=sort_key)


def _extract_logprob_stats(choice: dict[str, Any]) -> tuple[float | None, float | None]:
    lp = choice.get("logprobs")
    if not isinstance(lp, dict):
        return None, None
    content = lp.get("content")
    if not isinstance(content, list) or not content:
        return None, None
    vals = [float(item["logprob"]) for item in content if isinstance(item, dict) and isinstance(item.get("logprob"), (int, float))]
    if not vals:
        return None, None
    return sum(vals) / len(vals), min(vals)


def openai_chat_caller(base_url: str = "http://127.0.0.1:19090/v1", model: str = "qwen4", timeout: float = 300.0):
    url = base_url.rstrip("/") + "/chat/completions"

    def call(messages: list[dict[str, Any]], *, max_tokens: int = 4096, temperature: float = 0.2,
             thinking_temperature: float = 0.6, top_p: float = 0.95, reasoning_budget_tokens: int | None = None,
             logprobs: bool = True, reasoning_effort: str = "high") -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "thinking_temperature": thinking_temperature,
            "top_p": top_p,
            "top_k": 20,
            "stream": False,
            "reasoning_effort": reasoning_effort,
        }
        if reasoning_budget_tokens is not None:
            payload["reasoning_budget_tokens"] = reasoning_budget_tokens
        if logprobs:
            payload["logprobs"] = True
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8"))
        choice = body["choices"][0]
        msg = choice.get("message", {})
        usage = body.get("usage", {})
        details = usage.get("completion_tokens_details") or {}
        mean_lp, min_lp = _extract_logprob_stats(choice)
        return {
            "content": msg.get("content") or "",
            "reasoning": msg.get("reasoning_content") or "",
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "reasoning_tokens": int(details.get("reasoning_tokens") or 0),
            "mean_logprob": mean_lp,
            "min_logprob": min_lp,
            "finish_reason": choice.get("finish_reason") or "stop",
        }

    return call


def parse_probe_list(text: str, limit: int = 8) -> list[str]:
    cleaned = strip_thinking(text)
    m = JSON_ARR_RE.search(cleaned)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    blocked = (
        "import ", "__import__", "import(", "require(", "open(", "os.", "sys.",
        "subprocess", "process.", "fs.", "child_process", "eval(", "exec(",
    )
    out: list[str] = []
    for item in arr:
        if isinstance(item, str) and 1 <= len(item.strip()) <= 240:
            s = item.strip()
            if not any(bad in s for bad in blocked):
                out.append(s)
        if len(out) >= limit:
            break
    return out


def solve_coding_task(
    messages: list[dict[str, Any]],
    call_fn: Callable[..., dict[str, Any]],
    *,
    language: str = "auto",
    expect_single_block: bool = True,
    source_context: str | None = None,
    ambient_code: str | None = None,
    visible_checks: list[str] | None = None,
    visible_js_checks: list[tuple[str, str]] | None = None,
    forbid_top_level_assert: bool = False,
    allow_mbr: bool = True,
    max_tokens: int = 4096,
    reasoning_effort: str = "high",
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Run Pass 1 -> Deterministic Gate -> Error-Conditioned Repair / CodeT MBR-Exec."""
    user_text = "\n".join(
        m["content"] for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)
    )
    inferred_lang, inferred_ambient, inferred_src, single_unit = infer_prompt_context(user_text, language)
    lang = inferred_lang
    amb = inferred_ambient if ambient_code is None else ambient_code
    src_ctx = inferred_src if source_context is None else source_context
    if visible_checks is None and lang == "python" and src_ctx is None:
        visible_checks = extract_visible_checks_from_prompt(user_text)
    if visible_js_checks is None and lang == "javascript":
        visible_js_checks = extract_visible_js_checks_from_prompt(user_text)

    def _replace_last_user(content: str) -> list[dict[str, Any]]:
        prefix = list(messages[:-1]) if (messages and messages[-1].get("role") == "user") else list(messages)
        return prefix + [{"role": "user", "content": content}]

    def run_probes(code: str, probes: list[str]) -> tuple[tuple[tuple[bool, str], ...], int, int]:
        if lang == "javascript":
            return run_js_probes(code, probes, timeout_s=timeout_s)
        return run_python_probes(code, probes, ambient_code=amb, timeout_s=timeout_s)

    def make_candidate(label: str, reply: dict[str, Any]) -> Candidate:
        raw = reply["content"]
        gate = run_deterministic_gate(
            raw,
            language=lang,
            expect_single_block=expect_single_block,
            source_context=src_ctx,
            ambient_code=amb,
            single_unit=single_unit,
            visible_checks=visible_checks,
            visible_js_checks=visible_js_checks,
            forbid_top_level_assert=forbid_top_level_assert,
            timeout_s=timeout_s,
        )
        return Candidate(
            label=label,
            raw_content=raw,
            code=gate.code,
            gate=gate,
            reasoning_tokens=reply.get("reasoning_tokens", 0),
            completion_tokens=reply.get("completion_tokens", 0),
            mean_logprob=reply.get("mean_logprob"),
            min_logprob=reply.get("min_logprob"),
        )

    total_tokens = 0
    r1 = call_fn(
        messages,
        max_tokens=max_tokens,
        temperature=0.2,
        thinking_temperature=0.6,
        top_p=0.95,
        reasoning_effort=reasoning_effort,
    )
    total_tokens += r1.get("completion_tokens", 0)
    c1 = make_candidate("c1", r1)
    candidates = [c1]
    repaired = False

    # Case 1: Deterministic gate failed -> 1 prefix-preserving error-conditioned repair turn.
    if not c1.gate.ok:
        repair_msgs = list(messages) + [
            {"role": "assistant", "content": c1.raw_content},
            {
                "role": "user",
                "content": (
                    "The previous code failed automatic checks:\n"
                    f"{c1.gate.summary_error}\n\n"
                    "Fix the exact defect(s) above and output only the complete corrected implementation "
                    "in a single fenced code block."
                ),
            },
        ]
        rr = call_fn(
            repair_msgs,
            max_tokens=max_tokens,
            temperature=0.15,
            thinking_temperature=0.6,
            top_p=0.95,
            reasoning_effort=reasoning_effort,
        )
        total_tokens += rr.get("completion_tokens", 0)
        cr = make_candidate("c_repair", rr)
        candidates.append(cr)
        repaired = True

    best_so_far = next((c for c in reversed(candidates) if c.gate.ok), c1)
    rtok = best_so_far.reasoning_tokens or best_so_far.completion_tokens
    high_conf = (
        best_so_far.mean_logprob is not None
        and best_so_far.mean_logprob >= -0.06
        and (best_so_far.min_logprob is None or best_so_far.min_logprob >= -1.5)
    )
    # Case 2: High-confidence early exit when deterministic checks + visible example(s) passed.
    if best_so_far.gate.ok and best_so_far.gate.has_visible and rtok >= 64 and high_conf:
        return {
            "winner": best_so_far,
            "candidates": candidates,
            "mode": "early_exit_repaired" if repaired else "early_exit",
            "total_completion_tokens": total_tokens,
            "probes": [],
        }

    # Case 3: Untested / uncertain / still-failing -> CodeT / MBR-Exec (inputs-only probes!).
    if not allow_mbr or lang not in ("python", "javascript"):
        winner = select_mbr_candidate(candidates)
        return {
            "winner": winner,
            "candidates": candidates,
            "mode": "repaired" if repaired else "single_pass",
            "total_completion_tokens": total_tokens,
            "probes": [],
        }

    lang_label = "JavaScript" if lang == "javascript" else "Python"
    extra_rule = (
        "Do NOT use require/import/fs/process." if lang == "javascript"
        else "Do NOT import modules."
    )
    probe_prompt = _replace_last_user(
        f"<task>\n{user_text}\n</task>\n\n"
        f"Instead of solving the task, output ONLY a JSON array of 8 short {lang_label} expressions that call the requested function or class "
        "on adversarial boundary inputs (empty/0/1, duplicates/ties, negative/reverse direction, non-ASCII Unicode, "
        "rectangular dimensions, index/count boundaries, full iterator consumption). "
        f"Do NOT predict return values, do NOT include prose, {extra_rule}"
    )
    rp = call_fn(
        probe_prompt,
        max_tokens=1024,
        temperature=0.15,
        thinking_temperature=0.4,
        top_p=0.95,
        reasoning_budget_tokens=1536,
        logprobs=False,
        reasoning_effort=reasoning_effort,
    )
    total_tokens += rp.get("completion_tokens", 0)
    probes = parse_probe_list(rp["content"], limit=8)

    # Sample 2 diverse fresh candidates (no seed -> full DFlash 2 draw_drafts speed).
    for idx in (2, 3):
        ri = call_fn(
            messages,
            max_tokens=max_tokens,
            temperature=0.25,
            thinking_temperature=0.75,
            top_p=0.95,
            reasoning_effort=reasoning_effort,
        )
        total_tokens += ri.get("completion_tokens", 0)
        candidates.append(make_candidate(f"c{idx}", ri))

    if probes:
        for c in candidates:
            if c.gate.code.strip():
                c.probe_outputs, c.crashes, c.hard_crashes = run_probes(c.gate.code, probes)

    winner = select_mbr_candidate(candidates)
    valid_noncrash = [c for c in candidates if c.gate.ok and c.hard_crashes == 0 and c.probe_outputs]
    mode = "mbr_exec"
    if len(valid_noncrash) == 2 and valid_noncrash[0].probe_outputs != valid_noncrash[1].probe_outputs:
        a, b = valid_noncrash[0], valid_noncrash[1]
        disagree_idx = next(i for i in range(len(probes)) if a.probe_outputs[i] != b.probe_outputs[i])
        arb_msgs = _replace_last_user(
            f"{user_text}\n\n"
            f"Two candidate implementations disagree on boundary expression `{probes[disagree_idx]}`:\n"
            f"- Candidate A produced: {a.probe_outputs[disagree_idx][1]}\n"
            f"```{lang}\n{a.code}\n```\n"
            f"- Candidate B produced: {b.probe_outputs[disagree_idx][1]}\n"
            f"```{lang}\n{b.code}\n```\n\n"
            "Trace the specification step-by-step on that input to determine the exact correct behavior, "
            "then output only the single complete corrected implementation in one fenced code block."
        )
        ra = call_fn(
            arb_msgs,
            max_tokens=max_tokens,
            temperature=0.15,
            thinking_temperature=0.6,
            top_p=0.95,
            reasoning_effort=reasoning_effort,
        )
        total_tokens += ra.get("completion_tokens", 0)
        ca = make_candidate("c_arb", ra)
        if probes and ca.gate.code.strip():
            ca.probe_outputs, ca.crashes, ca.hard_crashes = run_probes(ca.gate.code, probes)
        candidates.append(ca)
        winner = select_mbr_candidate(candidates)
        mode = "mbr_exec_arb"

    return {
        "winner": winner,
        "candidates": candidates,
        "mode": mode,
        "total_completion_tokens": total_tokens,
        "probes": probes,
    }


def _make_proxy_handler(upstream_url: str, timeout: float):
    base = upstream_url.rstrip("/")

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _forward_raw(self, body: bytes | None) -> None:
            req = urllib.request.Request(
                base + self.path,
                data=body,
                headers={"Content-Type": self.headers.get("Content-Type", "application/json")},
                method=self.command,
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    self.send_response(resp.status)
                    for k, v in resp.headers.items():
                        if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                            self.send_header(k, v)
                    self.send_header("Connection", "close")
                    data = resp.read()
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
            except urllib.error.HTTPError as e:
                data = e.read()
                self.send_response(e.code)
                self.send_header("Content-Type", e.headers.get("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)

        def do_GET(self) -> None:
            self._forward_raw(None)

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(n) if n > 0 else b""
            if self.path.split("?", 1)[0] != "/v1/chat/completions":
                self._forward_raw(body)
                return
            try:
                req = json.loads(body.decode("utf-8"))
            except Exception:
                self._forward_raw(body)
                return
            # Pass tool-bearing requests straight through so interactive agent turns stay instant.
            if req.get("tools"):
                self._forward_raw(body)
                return
            stream = bool(req.get("stream"))
            call_fn = openai_chat_caller(base + "/v1", model=req.get("model", "qwen4"), timeout=timeout)
            result_box: dict[str, Any] = {}
            err_box: list[BaseException] = []

            def worker() -> None:
                try:
                    result_box.update(
                        solve_coding_task(
                            req.get("messages", []),
                            call_fn,
                            max_tokens=int(req.get("max_tokens") or 4096),
                            reasoning_effort=str(req.get("reasoning_effort") or "high"),
                        )
                    )
                except BaseException as exc:
                    err_box.append(exc)

            if not stream:
                worker()
                if err_box:
                    self._send_json(502, {"error": {"message": str(err_box[0])}})
                    return
                w: Candidate = result_box["winner"]
                self._send_json(200, self._openai_reply(req.get("model", "qwen4"), w, result_box))
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            t = threading.Thread(target=worker, daemon=True)
            t.start()
            while t.is_alive():
                t.join(timeout=5.0)
                if t.is_alive():
                    try:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                    except OSError:
                        return
            if err_box:
                err_chunk = {"error": {"message": str(err_box[0])}}
                self.wfile.write(f"data: {json.dumps(err_chunk)}\n\ndata: [DONE]\n\n".encode("utf-8"))
                return
            w = result_box["winner"]
            chunk = {
                "id": "chatcmpl-qwen-pro",
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": req.get("model", "qwen4"),
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": w.raw_content}, "finish_reason": "stop"}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode("utf-8"))
            self.wfile.flush()

        def _send_json(self, code: int, obj: dict[str, Any]) -> None:
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        @staticmethod
        def _openai_reply(model: str, winner: Candidate, info: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": "chatcmpl-qwen-pro",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": winner.raw_content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "completion_tokens": info["total_completion_tokens"],
                    "prompt_tokens": 0,
                    "total_tokens": info["total_completion_tokens"],
                },
                "qwen_pro": {
                    "mode": info["mode"],
                    "winner": winner.label,
                    "candidates": len(info["candidates"]),
                    "gate_ok": winner.gate.ok,
                    "cluster_size": winner.cluster_size,
                    "crashes": winner.crashes,
                },
            }

    return Handler


class _ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    ap = argparse.ArgumentParser(description="Zero-oracle Verify-and-Repair + MBR-Exec solver for Qwen4.")
    ap.add_argument("--serve", action="store_true", help="Run loopback OpenAI-compatible solver endpoint.")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=19091)
    ap.add_argument("--upstream", default="http://127.0.0.1:19090")
    ap.add_argument("--model", default="qwen4")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--language", default="auto")
    args = ap.parse_args()

    if args.serve:
        srv = _ThreadedServer((args.host, args.port), _make_proxy_handler(args.upstream, 300.0))
        print(f"qwen_pro_solver listening on http://{args.host}:{args.port} -> {args.upstream}", flush=True)
        srv.serve_forever()
        return 0
    if not args.prompt:
        ap.error("Provide --serve or --prompt")
    call_fn = openai_chat_caller(args.upstream.rstrip("/") + "/v1", model=args.model)
    out = solve_coding_task([{"role": "user", "content": args.prompt}], call_fn, language=args.language)
    print(out["winner"].raw_content)
    print(f"\n[mode={out['mode']} winner={out['winner'].label} tokens={out['total_completion_tokens']}]", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
