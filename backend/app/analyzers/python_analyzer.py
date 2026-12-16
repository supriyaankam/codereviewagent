"""
Python static analyzer — AST pass + Pylint pass.

SAFETY: submitted code is NEVER executed.
  - ast.parse()  only parses; it does not eval or exec.
  - Pylint runs via its Python API in-process against a tempfile; the file
    is never imported or run.
"""

import ast
import io
import json
import re
import sys
import tempfile
import os
import textwrap
from contextlib import redirect_stdout
from typing import Any


from pylint.lint import Run as PylintRun
from pylint.reporters.json_reporter import JSONReporter

from app.analyzers.base import Issue, Severity, Category


# ── Pylint message-id → (severity, category) mapping ────────────────────────

_PYLINT_MAP: dict[str, tuple[Severity, Category]] = {
    # Errors
    "E0001": (Severity.critical, Category.syntax),
    "E0100": (Severity.error,    Category.quality),
    "E0101": (Severity.error,    Category.quality),
    "E0102": (Severity.error,    Category.quality),
    "E0103": (Severity.error,    Category.quality),
    "E0104": (Severity.error,    Category.quality),
    "E0105": (Severity.error,    Category.quality),
    "E0106": (Severity.error,    Category.quality),
    "E0107": (Severity.error,    Category.quality),
    "E0108": (Severity.error,    Category.naming),
    "E0110": (Severity.error,    Category.quality),
    "E0111": (Severity.error,    Category.quality),
    "E0112": (Severity.error,    Category.quality),
    "E0113": (Severity.error,    Category.quality),
    "E0114": (Severity.error,    Category.quality),
    "E0115": (Severity.error,    Category.quality),
    "E0116": (Severity.error,    Category.quality),
    "E0117": (Severity.error,    Category.quality),
    "E0118": (Severity.error,    Category.quality),
    "E0119": (Severity.error,    Category.quality),
    "E0401": (Severity.error,    Category.quality),
    "E1101": (Severity.error,    Category.quality),
    # Warnings — unused
    "W0611": (Severity.warning,  Category.unused),
    "W0612": (Severity.warning,  Category.unused),
    "W0613": (Severity.warning,  Category.unused),
    "W0614": (Severity.warning,  Category.unused),
    "W0621": (Severity.warning,  Category.unused),
    "W0622": (Severity.warning,  Category.naming),
    # Warnings — general
    "W0101": (Severity.warning,  Category.quality),
    "W0102": (Severity.warning,  Category.quality),
    "W0104": (Severity.warning,  Category.quality),
    "W0105": (Severity.warning,  Category.quality),
    "W0107": (Severity.warning,  Category.quality),
    "W0108": (Severity.warning,  Category.quality),
    "W0109": (Severity.warning,  Category.quality),
    "W0110": (Severity.warning,  Category.quality),
    "W0120": (Severity.warning,  Category.quality),
    "W0122": (Severity.critical, Category.security),   # use of exec
    "W0123": (Severity.critical, Category.security),   # use of eval
    "W0150": (Severity.warning,  Category.quality),
    "W0199": (Severity.warning,  Category.quality),
    "W0301": (Severity.info,     Category.quality),
    "W0401": (Severity.warning,  Category.quality),
    "W0404": (Severity.warning,  Category.quality),
    "W0406": (Severity.warning,  Category.quality),
    "W0410": (Severity.warning,  Category.quality),
    # Naming
    "C0103": (Severity.info,     Category.naming),
    "C0104": (Severity.info,     Category.naming),
    "C0105": (Severity.info,     Category.naming),
    "C0106": (Severity.info,     Category.naming),
    # Documentation / style
    "C0114": (Severity.info,     Category.quality),
    "C0115": (Severity.info,     Category.quality),
    "C0116": (Severity.info,     Category.quality),
    "C0301": (Severity.info,     Category.quality),
    "C0302": (Severity.info,     Category.complexity),
    "C0303": (Severity.info,     Category.quality),
    "C0304": (Severity.info,     Category.quality),
    "C0305": (Severity.info,     Category.quality),
    "C0321": (Severity.info,     Category.quality),
    "C0325": (Severity.info,     Category.quality),
    "C0326": (Severity.info,     Category.quality),
    "C0327": (Severity.info,     Category.quality),
    "C0328": (Severity.info,     Category.quality),
    # Refactoring / complexity
    "R0201": (Severity.info,     Category.quality),
    "R0205": (Severity.info,     Category.quality),
    "R0801": (Severity.warning,  Category.quality),
    "R0901": (Severity.warning,  Category.complexity),
    "R0902": (Severity.warning,  Category.complexity),
    "R0903": (Severity.info,     Category.complexity),
    "R0904": (Severity.warning,  Category.complexity),
    "R0911": (Severity.warning,  Category.complexity),
    "R0912": (Severity.warning,  Category.complexity),
    "R0913": (Severity.warning,  Category.complexity),
    "R0914": (Severity.warning,  Category.complexity),
    "R0915": (Severity.warning,  Category.complexity),
    "R0916": (Severity.warning,  Category.complexity),
}

_PYLINT_SEVERITY_FALLBACK: dict[str, Severity] = {
    "E": Severity.error,
    "F": Severity.critical,
    "W": Severity.warning,
    "C": Severity.info,
    "R": Severity.info,
}

_PYLINT_CATEGORY_FALLBACK: dict[str, Category] = {
    "E": Category.quality,
    "F": Category.quality,
    "W": Category.quality,
    "C": Category.quality,
    "R": Category.complexity,
}


# ── AST helpers ───────────────────────────────────────────────────────────────

class _ScopeBindingCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.names: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.names.add(node.id)

    def visit_Import(self, node: ast.Import) -> None:  # noqa: N802
        self.names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # noqa: N802
        self.names.update(alias.asname or alias.name for alias in node.names)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        self.names.add(node.name)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:  # noqa: N802
        self.names.add(node.name)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:  # noqa: N802
        if node.name:
            self.names.add(node.name)
        self.generic_visit(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:  # noqa: N802
        return


def _bound_names(nodes: list[ast.stmt]) -> set[str]:
    collector = _ScopeBindingCollector()
    for node in nodes:
        collector.visit(node)
    return collector.names


class _ASTVisitor(ast.NodeVisitor):
    """Single-pass AST walker that collects multiple issue types."""

    def __init__(self, tree: ast.Module) -> None:
        self.issues: list[Issue] = []
        self._module_names = _bound_names(tree.body)
        self._function_names: list[set[str]] = []
        self._class_names: list[set[str]] = []

    # ── dangerous built-in calls ────────────────────────────────────────────

    _DANGEROUS_CALLS = {
        "eval":       ("Use of eval()", "eval() executes arbitrary code strings.",
                       "Never use eval() on untrusted input. Consider safer alternatives like ast.literal_eval()."),
        "exec":       ("Use of exec()", "exec() executes arbitrary code strings.",
                       "Remove exec() calls. Refactor to explicit function calls."),
    }

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        name = None
        if isinstance(node.func, ast.Name):
            name = node.func.id

        shadowed = name in self._module_names or any(
            name in scope for scope in self._function_names
        )
        if not self._function_names:
            shadowed = shadowed or any(name in scope for scope in self._class_names)
        if name in self._DANGEROUS_CALLS and not shadowed:
            title, desc, rec = self._DANGEROUS_CALLS[name]
            self.issues.append(Issue(
                category=Category.security,
                severity=Severity.critical,
                title=title,
                description=desc,
                recommendation=rec,
                line=node.lineno,
                source="ast",
            ))
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:  # noqa: N802
        for expression in (*node.decorator_list, *node.bases):
            self.visit(expression)
        for keyword in node.keywords:
            self.visit(keyword.value)
        self._class_names.append(_bound_names(node.body))
        for statement in node.body:
            self.visit(statement)
        self._class_names.pop()

    def visit_Lambda(self, node: ast.Lambda) -> None:  # noqa: N802
        for default in node.args.defaults + node.args.kw_defaults:
            if default is not None:
                self.visit(default)
        local_names = {
            argument.arg
            for argument in (
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
            )
        }
        if node.args.vararg:
            local_names.add(node.args.vararg.arg)
        if node.args.kwarg:
            local_names.add(node.args.kwarg.arg)
        self._function_names.append(local_names)
        self.visit(node.body)
        self._function_names.pop()

    # ── bare except ─────────────────────────────────────────────────────────

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:  # noqa: N802
        if node.type is None:
            self.issues.append(Issue(
                category=Category.quality,
                severity=Severity.warning,
                title="Bare except clause",
                description="A bare `except:` catches all exceptions including KeyboardInterrupt and SystemExit.",
                recommendation="Catch specific exception types, e.g. `except ValueError:`.",
                line=node.lineno,
                source="ast",
            ))
        self.generic_visit(node)

    # ── mutable default arguments ────────────────────────────────────────────

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        for expression in node.decorator_list:
            self.visit(expression)
        for default in node.args.defaults + node.args.kw_defaults:
            if default is not None:
                self.visit(default)
        for argument in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ):
            if argument.annotation:
                self.visit(argument.annotation)
        if node.args.vararg and node.args.vararg.annotation:
            self.visit(node.args.vararg.annotation)
        if node.args.kwarg and node.args.kwarg.annotation:
            self.visit(node.args.kwarg.annotation)
        if node.returns:
            self.visit(node.returns)

        local_names = _bound_names(node.body)
        local_names.update(
            argument.arg
            for argument in (
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
            )
        )
        if node.args.vararg:
            local_names.add(node.args.vararg.arg)
        if node.args.kwarg:
            local_names.add(node.args.kwarg.arg)
        self._function_names.append(local_names)
        self._check_mutable_defaults(node)
        self._check_function_complexity(node)
        for statement in node.body:
            self.visit(statement)
        self._function_names.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # same checks apply

    def _check_mutable_defaults(self, node: ast.FunctionDef) -> None:
        mutable_types = (ast.List, ast.Dict, ast.Set)
        for default in node.args.defaults + node.args.kw_defaults:
            if default is not None and isinstance(default, mutable_types):
                self.issues.append(Issue(
                    category=Category.quality,
                    severity=Severity.warning,
                    title="Mutable default argument",
                    description=f"Function `{node.name}` uses a mutable object as a default argument. "
                                "This object is shared across all calls.",
                    recommendation="Use `None` as the default and initialise inside the function body.",
                    line=node.lineno,
                    source="ast",
                ))
                break

    def _check_function_complexity(self, node: ast.FunctionDef) -> None:
        """Flag functions whose body is very long (> 60 logical lines)."""
        body_lines = (node.end_lineno or node.lineno) - node.lineno
        if body_lines > 60:
            self.issues.append(Issue(
                category=Category.complexity,
                severity=Severity.warning,
                title="Long function body",
                description=f"Function `{node.name}` spans {body_lines} lines.",
                recommendation="Break the function into smaller, single-purpose functions.",
                line=node.lineno,
                source="ast",
            ))

    # ── assert in production code ────────────────────────────────────────────

    def visit_Assert(self, node: ast.Assert) -> None:  # noqa: N802
        self.issues.append(Issue(
            category=Category.quality,
            severity=Severity.info,
            title="Use of assert statement",
            description="assert statements are disabled when Python is run with optimisations (-O flag).",
            recommendation="Use explicit if/raise patterns for runtime validation in production code.",
            line=node.lineno,
            source="ast",
        ))
        self.generic_visit(node)

    # ── global / nonlocal ────────────────────────────────────────────────────

    def visit_Global(self, node: ast.Global) -> None:  # noqa: N802
        self.issues.append(Issue(
            category=Category.quality,
            severity=Severity.info,
            title="Use of global statement",
            description=f"Global variables make code harder to reason about: {', '.join(node.names)}.",
            recommendation="Consider encapsulating state in a class or passing values explicitly.",
            line=node.lineno,
            source="ast",
        ))
        self.generic_visit(node)


def _function_body_may_fall_through(statements: list[ast.stmt]) -> bool:
    for statement in statements:
        if isinstance(statement, (ast.Return, ast.Raise)):
            return False
        if (
            isinstance(statement, ast.If)
            and statement.orelse
            and not _function_body_may_fall_through(statement.body)
            and not _function_body_may_fall_through(statement.orelse)
        ):
            return False
    return True


def _function_may_return_none(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if function.returns is not None:
        annotation_nodes = ast.walk(function.returns)
        if any(
            (isinstance(node, ast.Name) and node.id == "Optional")
            or (isinstance(node, ast.Attribute) and node.attr == "Optional")
            or (isinstance(node, ast.Constant) and node.value is None)
            for node in annotation_nodes
        ):
            return True

    mapping_types = {"dict", "Dict", "Mapping", "MutableMapping", "defaultdict"}
    mapping_parameters = {
        arg.arg for arg in (
            *function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs
        )
        if arg.annotation and any(
            (isinstance(node, ast.Name) and node.id in mapping_types)
            or (isinstance(node, ast.Attribute) and node.attr in mapping_types)
            for node in ast.walk(arg.annotation)
        )
    }
    has_none_return = False
    nodes = list(function.body)
    while nodes:
        node = nodes.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Return):
            if node.value is None or (
                isinstance(node.value, ast.Constant) and node.value.value is None
            ):
                has_none_return = True
            elif (
                isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == "get"
                and isinstance(node.value.func.value, ast.Name)
                and node.value.func.value.id in mapping_parameters
            ):
                has_none_return = True
        nodes.extend(ast.iter_child_nodes(node))

    return has_none_return or _function_body_may_fall_through(function.body)


def _target_names(target: ast.expr) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        return set().union(*(_target_names(element) for element in target.elts))
    return set()


def _guarded_name(test: ast.expr) -> tuple[str, bool] | None:
    if isinstance(test, ast.Name):
        return test.id, True
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and isinstance(test.operand, ast.Name):
        return test.operand.id, False
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
        left, right = test.left, test.comparators[0]
        if isinstance(left, ast.Name) and isinstance(right, ast.Constant) and right.value is None:
            if isinstance(test.ops[0], (ast.IsNot, ast.NotEq)):
                return left.id, True
            if isinstance(test.ops[0], (ast.Is, ast.Eq)):
                return left.id, False
    return None


class _OptionalDereferenceAnalyzer:
    _MAPPING_TYPES = {"dict", "Dict", "Mapping", "MutableMapping", "defaultdict"}

    def __init__(self, tree: ast.Module) -> None:
        self.issues: list[Issue] = []
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | None] = {}
        self.methods: list[dict[str, ast.FunctionDef | ast.AsyncFunctionDef | None]] = []
        for statement in tree.body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._add_unique(self.functions, statement.name, statement)
            elif isinstance(statement, ast.ClassDef):
                methods: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | None] = {}
                for member in statement.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self._add_unique(methods, member.name, member)
                self.methods.append(methods)

        for methods in self.methods:
            for function in methods.values():
                if function:
                    self._analyze_function(function, methods)
        for function in self.functions.values():
            if function:
                self._analyze_function(function, None)

    @staticmethod
    def _add_unique(mapping: dict, name: str, function: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        mapping[name] = function if name not in mapping else None

    def _mapping_names(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
        names = set()
        for argument in (
            *function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs
        ):
            if argument.annotation and any(
                (isinstance(node, ast.Name) and node.id in self._MAPPING_TYPES)
                or (isinstance(node, ast.Attribute) and node.attr in self._MAPPING_TYPES)
                for node in ast.walk(argument.annotation)
            ):
                names.add(argument.arg)
        return names

    def _call_may_return_none(
        self,
        call: ast.Call,
        function: ast.FunctionDef | ast.AsyncFunctionDef,
        local_names: set[str],
        methods: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | None] | None,
        mapping_names: set[str],
    ) -> str | None:
        if isinstance(call.func, ast.Name):
            name = call.func.id
            called = self.functions.get(name) if name != function.name and name not in local_names else None
        elif isinstance(call.func, ast.Attribute):
            receiver = call.func.value
            if (
                call.func.attr == "get"
                and isinstance(receiver, ast.Name)
                and receiver.id in mapping_names
            ):
                return f"`{receiver.id}.get()`"
            called = (
                methods.get(call.func.attr)
                if methods is not None and isinstance(receiver, ast.Name) and receiver.id in {"self", "cls"}
                else None
            )
        else:
            called = None
        if called is not None and _function_may_return_none(called):
            return f"`{called.name}()`"
        return None

    def _analyze_function(
        self,
        function: ast.FunctionDef | ast.AsyncFunctionDef,
        methods: dict[str, ast.FunctionDef | ast.AsyncFunctionDef | None] | None,
    ) -> None:
        local_names = _bound_names(function.body)
        local_names.update(arg.arg for arg in (
            *function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs
        ))
        if function.args.vararg:
            local_names.add(function.args.vararg.arg)
        if function.args.kwarg:
            local_names.add(function.args.kwarg.arg)
        context = (function, local_names, methods, self._mapping_names(function))
        self._analyze_suite(function.body, set(), context)

    def _check_expression(self, statement: ast.AST, nullable: set[str], context: tuple) -> None:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        function, local_names, methods, mapping_names = context
        nodes = [statement]
        while nodes:
            node = nodes.pop()
            if node is not statement and isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
            ):
                continue
            if isinstance(node, (ast.Attribute, ast.Subscript)):
                base = node.value
                expression = (
                    f"`{base.id}`"
                    if isinstance(base, ast.Name) and base.id in nullable
                    else self._call_may_return_none(base, function, local_names, methods, mapping_names)
                    if isinstance(base, ast.Call)
                    else None
                )
                if expression is not None:
                    if isinstance(node, ast.Attribute):
                        column = max(1, node.end_col_offset - len(node.attr))
                        access = f"attribute `{node.attr}`"
                    else:
                        column = (getattr(base, "end_col_offset", node.col_offset) or node.col_offset) + 1
                        access = "dictionary key or item"
                    self.issues.append(Issue(
                        category=Category.correctness,
                        severity=Severity.error,
                        title="Possible None dereference",
                        description=(
                            f"{expression} may evaluate to None before this {access} access "
                            f"in `{function.name}`."
                        ),
                        recommendation=(
                            "Check for None before accessing the result, or handle the missing-result case."
                        ),
                        line=node.lineno,
                        source="ast",
                        column=column,
                    ))
            nodes.extend(ast.iter_child_nodes(node))

    def _analyze_suite(self, statements: list[ast.stmt], state: set[str], context: tuple) -> tuple[set[str], bool]:
        for statement in statements:
            if isinstance(statement, ast.If):
                self._check_expression(statement.test, state, context)
                guard = _guarded_name(statement.test)
                body_state, else_state = set(state), set(state)
                if guard is not None:
                    name, body_safe = guard
                    (body_state if body_safe else else_state).discard(name)
                body_after, body_continues = self._analyze_suite(statement.body, body_state, context)
                else_after, else_continues = self._analyze_suite(statement.orelse, else_state, context)
                states = [s for s, continues in ((body_after, body_continues), (else_after, else_continues)) if continues]
                if not states:
                    return state, False
                state = set.union(*states)
                continue

            if isinstance(statement, ast.Assert):
                self._check_expression(statement.test, state, context)
                guard = _guarded_name(statement.test)
                if guard is not None and guard[1]:
                    state.discard(guard[0])
                continue

            self._check_expression(statement, state, context)
            if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                assigned = set().union(*(_target_names(target) for target in targets))
                value = statement.value
                optional = False
                if isinstance(value, ast.Call):
                    optional = self._call_may_return_none(
                        value, context[0], context[1], context[2], context[3]
                    ) is not None
                elif isinstance(value, ast.Name):
                    optional = value.id in state
                state.difference_update(assigned)
                if optional:
                    state.update(assigned)
            elif isinstance(statement, (ast.Return, ast.Raise)):
                return state, False
        return state, True


# ── Syntax check ─────────────────────────────────────────────────────────────

def check_syntax(code: str) -> list[Issue]:
    """Return a single Issue if the code has a syntax error, else []."""
    try:
        ast.parse(code)
        return []
    except SyntaxError as exc:
        return [Issue(
            category=Category.syntax,
            severity=Severity.critical,
            title="Syntax error",
            description=f"{exc.msg} (line {exc.lineno}, col {exc.offset})",
            recommendation="Fix the syntax error before re-submitting for analysis.",
            line=exc.lineno or 0,
            source="syntax",
            column=exc.offset or 0,
        )]


# ── AST analysis ─────────────────────────────────────────────────────────────

def run_ast_analysis(code: str) -> list[Issue]:
    """Walk the AST and return structural issues. Never executes the code."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []   # syntax errors are reported separately

    visitor = _ASTVisitor(tree)
    visitor.visit(tree)
    visitor.issues.extend(_OptionalDereferenceAnalyzer(tree).issues)
    return visitor.issues


# ── Pylint analysis ───────────────────────────────────────────────────────────

def run_pylint_analysis(code: str) -> list[Issue]:
    """
    Run Pylint against a tempfile (never imported/executed).
    Returns a list of Issues parsed from Pylint's JSON output.
    """
    issues: list[Issue] = []

    # Write to a named tempfile — Pylint needs a real path
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".py",
        prefix="cra_lint_",
        delete=False,
        encoding="utf-8",
    ) as tmp:
        tmp.write(code)
        tmp_path = tmp.name

    try:
        output_buf = io.StringIO()
        reporter = JSONReporter(output_buf)

        pylint_args = [
            tmp_path,
            "--output-format=json",
            "--score=no",
            # Disable messages we don't care about at this stage
            "--disable=C0411,C0412,C0413,C0414,C0415",
            "--disable=R0401",
            "--max-line-length=120",
            "--persistent=no",
        ]

        try:
            with redirect_stdout(output_buf):
                PylintRun(pylint_args, reporter=reporter, exit=False)
        except SystemExit:
            pass

        raw = output_buf.getvalue().strip()
        if not raw:
            return []

        messages: list[dict[str, Any]] = json.loads(raw)

        for msg in messages:
            msg_id: str = msg.get("message-id", "")
            msg_type: str = msg.get("type", "").upper()[:1]

            if msg_id in _PYLINT_MAP:
                severity, category = _PYLINT_MAP[msg_id]
            else:
                severity = _PYLINT_SEVERITY_FALLBACK.get(msg_type, Severity.info)
                category = _PYLINT_CATEGORY_FALLBACK.get(msg_type, Category.quality)

            issues.append(Issue(
                category=category,
                severity=severity,
                title=f"[{msg_id}] {msg.get('symbol', 'pylint')}",
                description=msg.get("message", ""),
                recommendation=_pylint_recommendation(msg_id, msg.get("symbol", "")),
                line=msg.get("line", 0),
                source="pylint",
                column=msg.get("column", 0),
            ))
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    return issues


def _pylint_recommendation(msg_id: str, symbol: str) -> str:
    """Return a human-friendly recommendation for common Pylint codes."""
    recs: dict[str, str] = {
        "C0103": "Rename to follow PEP 8 conventions (snake_case for variables/functions, PascalCase for classes).",
        "C0114": "Add a module-level docstring describing the purpose of this file.",
        "C0115": "Add a class-level docstring.",
        "C0116": "Add a docstring to this function/method.",
        "C0301": "Break the line to stay within the configured line-length limit.",
        "W0611": "Remove the unused import to keep the namespace clean.",
        "W0612": "Remove or use the variable. Prefix with _ if intentionally unused.",
        "W0613": "Remove or use the parameter. Prefix with _ if intentionally unused.",
        "W0621": "Rename to avoid shadowing an outer-scope variable.",
        "W0622": "Rename to avoid shadowing a Python built-in.",
        "W0102": "Use None as the default and initialise inside the function.",
        "W0122": "Remove exec() — it is a security risk and makes code hard to analyse.",
        "W0123": "Replace eval() with ast.literal_eval() or a safer alternative.",
        "R0912": "Reduce the number of branches by extracting helper functions or using early returns.",
        "R0913": "Reduce the number of parameters by grouping related arguments into a data class.",
        "R0914": "Reduce local variable count by extracting sub-functions.",
        "R0915": "Break the function into smaller, single-purpose functions.",
        "E0001": "Fix the syntax error shown in the description.",
        "E0401": "Ensure the module is installed and importable in the current environment.",
    }
    return recs.get(msg_id, f"Consult the Pylint documentation for `{symbol}` ({msg_id}).")
