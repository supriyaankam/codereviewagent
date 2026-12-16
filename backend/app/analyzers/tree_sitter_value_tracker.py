"""Scope-aware, straight-line numeric value tracking for Tree-sitter languages."""

from __future__ import annotations

from dataclasses import dataclass, field

from tree_sitter import Node

from app.analyzers.abstract_value import (
    AbstractValue,
    UNKNOWN,
    Unknown,
    compare_numeric_values,
    evaluate_numeric_expression,
    is_known_zero,
)
from app.analyzers.base import Category, Issue, Severity
from app.analyzers.language_analyzer import _parse_source, canonical_language
from app.analyzers.tree_sitter_numeric import (
    OPERATOR_OVERLOAD_LANGUAGES,
    is_confidently_numeric_operand,
)


@dataclass(frozen=True)
class _LanguageAdapter:
    identifier_types: frozenset[str]
    function_types: frozenset[str]
    block_types: frozenset[str]
    declaration_types: frozenset[str]
    assignment_types: frozenset[str]
    control_types: frozenset[str]
    call_types: frozenset[str]
    function_scoped_assignments: bool = False


_COMMON_CONTROLS = frozenset({
    "catch_clause",
    "conditional_expression",
    "do_statement",
    "do_while_statement",
    "for_expression",
    "for_in_statement",
    "for_statement",
    "guard_statement",
    "if_expression",
    "if_statement",
    "loop_expression",
    "match_expression",
    "match_statement",
    "repeat_statement",
    "repeat_while_statement",
    "switch_expression",
    "switch_statement",
    "try_expression",
    "try_statement",
    "when_expression",
    "while_expression",
    "while_statement",
})
_CONDITION_STATEMENT_TYPES = {
    "python": {"if_statement", "while_statement"},
    "javascript": {"if_statement", "while_statement"},
    "typescript": {"if_statement", "while_statement"},
    "java": {"if_statement", "while_statement"},
    "csharp": {"if_statement", "while_statement"},
    "c": {"if_statement", "while_statement"},
    "cpp": {"if_statement", "while_statement"},
    "go": {"if_statement", "for_statement"},
    "rust": {"if_expression", "while_expression"},
    "php": {"if_statement", "while_statement"},
    "kotlin": {"if_expression", "while_statement"},
}
_COMPARISON_NODE_TYPES = {
    "python": {"comparison_operator"},
    "javascript": {"binary_expression"},
    "typescript": {"binary_expression"},
    "java": {"binary_expression"},
    "csharp": {"binary_expression"},
    "c": {"binary_expression"},
    "cpp": {"binary_expression"},
    "go": {"binary_expression"},
    "rust": {"binary_expression"},
    "php": {"binary_expression"},
    "kotlin": {"comparison_expression"},
}
_VARIABLE_COMPARISON_LANGUAGES = {
    "python",
    "javascript",
    "typescript",
    "java",
    "c",
    "go",
    "rust",
    "php",
    "kotlin",
}
_UNINITIALIZED_READ_LANGUAGES = frozenset({
    "c",
    "csharp",
    "java",
    "kotlin",
    "rust",
    "swift",
})
_BRANCH_MERGE_LANGUAGES = frozenset({
    "c",
    "csharp",
    "go",
    "java",
    "kotlin",
    "rust",
})
_SIMPLE_IF_TYPES = {
    "c": {"if_statement"},
    "csharp": {"if_statement"},
    "go": {"if_statement"},
    "java": {"if_statement"},
    "kotlin": {"if_expression"},
    "rust": {"if_expression"},
}
_UNUSED_ASSIGNMENT_LANGUAGES = frozenset({
    "c",
    "csharp",
    "go",
    "java",
    "kotlin",
    "rust",
    "swift",
})
_BRANCH_VALUE_LANGUAGES = frozenset({
    "c",
    "go",
    "java",
})
_COMPARISON_OPERATORS = frozenset({
    "==",
    "===",
    "!=",
    "!==",
    "<",
    "<=",
    ">",
    ">=",
})
_CONDITION_WRAPPER_TYPES = frozenset({
    "condition_clause",
    "expression_list",
    "parenthesized",
    "parenthesized_expression",
    "parenthesized_statements",
    "tuple_expression",
})
_SIDE_EFFECT_READ_TYPES = frozenset({
    "element_access_expression",
    "field_expression",
    "member_access_expression",
    "member_expression",
    "object_access_expression",
    "selector_expression",
    "subscript_expression",
})
_COMMON_CALLS = frozenset({
    "call",
    "call_expression",
    "command",
    "command_call",
    "function_call_expression",
    "macro_invocation",
    "member_call_expression",
    "method_call_expression",
    "method_invocation",
    "new_expression",
    "object_creation_expression",
    "scoped_call_expression",
})
_ASSIGNMENT_OPERATORS = frozenset({
    "=",
    ":=",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
    "<<=",
    ">>=",
    "++",
    "--",
})
_UPDATE_TYPES = frozenset({
    "augmented_assignment",
    "augmented_assignment_expression",
    "compound_assignment",
    "compound_assignment_expr",
    "operator_assignment",
    "postfix_unary_expression",
    "prefix_unary_expression",
    "update_expression",
})
_TARGET_WRAPPER_TYPES = frozenset({
    "directly_assignable_expression",
    "expression_list",
    "left_hand_side_expression",
    "parenthesized_expression",
    "pattern",
    "variable_declaration",
})
_DECLARATION_CONTAINERS = frozenset({
    "declaration",
    "declaration_list",
    "lexical_declaration",
    "local_declaration_statement",
    "local_variable_declaration",
    "var_declaration",
    "variable_declaration",
})
_STRUCTURAL_CONTAINERS = frozenset({
    "block",
    "body_statement",
    "class_body",
    "class_declaration",
    "class_definition",
    "class_declaration_list",
    "compilation_unit",
    "compound_statement",
    "function_body",
    "interface_declaration",
    "module",
    "namespace_declaration",
    "program",
    "source_file",
    "statement_block",
    "statement_list",
    "statements",
    "struct_declaration",
})


def _adapter(
    identifiers: set[str],
    functions: set[str],
    blocks: set[str],
    declarations: set[str],
    assignments: set[str],
    calls: set[str] | None = None,
    function_scoped_assignments: bool = False,
) -> _LanguageAdapter:
    return _LanguageAdapter(
        frozenset(identifiers),
        frozenset(functions),
        frozenset(blocks),
        frozenset(declarations),
        frozenset(assignments | _UPDATE_TYPES),
        _COMMON_CONTROLS,
        frozenset(calls or _COMMON_CALLS),
        function_scoped_assignments,
    )


_ADAPTERS = {
    "python": _adapter(
        {"identifier"},
        {"function_definition", "lambda"},
        {"class_definition"},
        set(),
        {"assignment", "augmented_assignment", "named_expression"},
        function_scoped_assignments=True,
    ),
    "javascript": _adapter(
        {"identifier"},
        {
            "arrow_function", "function_declaration", "function_expression",
            "generator_function_declaration", "method_definition",
        },
        {"class_body", "statement_block"},
        {"variable_declarator"},
        {"assignment_expression"},
    ),
    "typescript": _adapter(
        {"identifier"},
        {
            "arrow_function", "function_declaration", "function_expression",
            "generator_function_declaration", "method_definition",
        },
        {"class_body", "statement_block"},
        {"variable_declarator"},
        {"assignment_expression"},
    ),
    "java": _adapter(
        {"identifier"},
        {"constructor_declaration", "lambda_expression", "method_declaration"},
        {"block", "class_body"},
        {"variable_declarator"},
        {"assignment_expression"},
    ),
    "csharp": _adapter(
        {"identifier"},
        {
            "anonymous_method_expression", "constructor_declaration",
            "lambda_expression", "local_function_statement", "method_declaration",
        },
        {"block", "declaration_list"},
        {"variable_declarator"},
        {"assignment_expression"},
    ),
    "c": _adapter(
        {"identifier"},
        {"function_definition"},
        {"compound_statement"},
        {"init_declarator"},
        {"assignment_expression"},
    ),
    "cpp": _adapter(
        {"identifier"},
        {"function_definition", "lambda_expression"},
        {"compound_statement", "field_declaration_list"},
        {"init_declarator"},
        {"assignment_expression"},
    ),
    "go": _adapter(
        {"identifier"},
        {"func_literal", "function_declaration", "method_declaration"},
        {"block"},
        {"short_var_declaration", "var_spec"},
        {"assignment_statement"},
    ),
    "rust": _adapter(
        {"identifier"},
        {"closure_expression", "function_item"},
        {"block"},
        {"let_declaration"},
        {"assignment_expression"},
    ),
    "ruby": _adapter(
        {"identifier"},
        {"method", "singleton_method"},
        {"class", "module"},
        set(),
        {"assignment", "operator_assignment"},
        function_scoped_assignments=True,
    ),
    "php": _adapter(
        {"variable_name"},
        {"anonymous_function", "arrow_function", "function_definition", "method_declaration"},
        {"class_declaration_list"},
        set(),
        {"assignment_expression", "augmented_assignment_expression"},
        function_scoped_assignments=True,
    ),
    "swift": _adapter(
        {"simple_identifier"},
        {"function_declaration", "initializer_declaration", "lambda_literal"},
        {"class_body", "function_body"},
        {"property_declaration"},
        {"assignment"},
    ),
    "kotlin": _adapter(
        {"simple_identifier"},
        {"anonymous_function", "function_declaration"},
        {"class_body", "function_body"},
        {"property_declaration"},
        {"assignment"},
    ),
}


def _walk(node: Node):
    yield node
    for child in node.children:
        yield from _walk(child)


def _unwrap_target(node: Node | None, adapter: _LanguageAdapter) -> Node | None:
    while (
        node is not None
        and node.type in _TARGET_WRAPPER_TYPES
        and len(node.named_children) == 1
    ):
        node = node.named_children[0]
    return node if node is not None and node.type in adapter.identifier_types else None


def _target_names(node: Node | None, adapter: _LanguageAdapter) -> list[str]:
    if node is None:
        return []
    return list(dict.fromkeys(
        candidate.text.decode("utf-8")
        for candidate in _walk(node)
        if candidate.type in adapter.identifier_types
    ))


def _node_operator(node: Node) -> str:
    operator = node.child_by_field_name("operator")
    if operator is not None:
        return operator.text.decode("utf-8")
    return next(
        (
            child.text.decode("utf-8")
            for child in node.children
            if not child.is_named
            and child.text.decode("utf-8") in _ASSIGNMENT_OPERATORS
        ),
        "",
    )


def _initializer(node: Node) -> Node | None:
    for field_name in ("value", "right", "initializer"):
        value = node.child_by_field_name(field_name)
        if value is not None:
            if value.type == "expression_list" and len(value.named_children) == 1:
                return value.named_children[0]
            return value

    for child in node.named_children:
        if child.type in {"equals_value_clause", "initializer_expression"}:
            value = child.child_by_field_name("value")
            if value is not None:
                return value
            if child.named_children:
                return child.named_children[-1]
    if node.type == "variable_declarator" and len(node.named_children) > 1:
        return node.named_children[-1]
    return None


def _declaration_target(node: Node, adapter: _LanguageAdapter) -> Node | None:
    name = node.child_by_field_name("name")
    if name is not None:
        simple = _unwrap_target(name, adapter)
        if simple is not None:
            return simple

    if node.type == "init_declarator":
        declarator = node.child_by_field_name("declarator")
        return _unwrap_target(declarator, adapter)

    value = _initializer(node)
    for child in node.named_children:
        if child is value:
            break
        simple = _unwrap_target(child, adapter)
        if simple is not None:
            return simple

    identifiers = _target_names(node, adapter)
    if len(identifiers) == 1:
        return next(
            candidate
            for candidate in _walk(node)
            if candidate.type in adapter.identifier_types
            and candidate.text.decode("utf-8") == identifiers[0]
        )
    return None


def _declaration_kind(node: Node, language: str) -> tuple[bool, bool]:
    """Return (function_scoped, immutable) for the declaration."""
    if language in {"javascript", "typescript"}:
        ancestor = node.parent
        while ancestor is not None and ancestor.type not in {
            "lexical_declaration",
            "variable_declaration",
        }:
            ancestor = ancestor.parent
        if ancestor is not None:
            kind = ancestor.type
            if kind == "variable_declaration":
                return True, False
            return False, ancestor.text.decode("utf-8").lstrip().startswith("const ")

    if node.type == "let_declaration" and language == "rust":
        mutable = any(child.type == "mutable_specifier" for child in node.named_children)
        return False, not mutable
    if node.type == "property_declaration" and language == "swift":
        binding = next(
            (child.text.decode("utf-8") for child in node.named_children
             if child.type == "value_binding_pattern"),
            "",
        )
        return False, binding == "let"
    if node.type == "property_declaration" and language == "kotlin":
        binding = next(
            (child.text.decode("utf-8") for child in node.named_children
             if child.type == "binding_pattern_kind"),
            "",
        )
        return False, binding == "val"
    return False, False


@dataclass
class _Write:
    names: list[str]
    value: Node | None
    declaration: bool
    supported: bool
    function_scoped: bool = False
    immutable: bool = False


def _extract_write(node: Node, language: str, adapter: _LanguageAdapter) -> _Write | None:
    if node.type in adapter.declaration_types:
        target = _declaration_target(node, adapter)
        names = _target_names(target, adapter) if target is not None else _target_names(node, adapter)
        function_scoped, immutable = _declaration_kind(node, language)
        if node.type == "short_var_declaration":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            target = _unwrap_target(left, adapter)
            names = _target_names(left, adapter)
            value = (
                right.named_children[0]
                if right is not None and len(right.named_children) == 1
                else right
            )
            supported = target is not None and len(names) == 1
        else:
            value = _initializer(node)
            if node.type == "property_declaration" and language == "kotlin":
                target = next(
                    (
                        candidate
                        for child in node.named_children
                        if child.type == "variable_declaration"
                        for candidate in _walk(child)
                        if candidate.type in adapter.identifier_types
                    ),
                    None,
                )
                names = _target_names(target, adapter)
                value = next(
                    (
                        child for child in node.named_children
                        if child is not target
                        and child.type not in {"binding_pattern_kind", "variable_declaration"}
                    ),
                    None,
                )
            supported = target is not None and len(names) == 1
        if node.type == "var_spec" and value is not None and value.type in {
            "type_identifier",
            "type",
        }:
            value = None
        return _Write(names, value, True, supported, function_scoped, immutable)

    if node.type in adapter.assignment_types:
        left = node.child_by_field_name("left")
        if left is None and node.named_children:
            left = node.named_children[0]
        right = node.child_by_field_name("right")
        if right is None and len(node.named_children) >= 2:
            right = node.named_children[-1]
        operator = _node_operator(node)
        target = _unwrap_target(left, adapter)
        names = _target_names(left, adapter)
        is_declaration = node.type == "short_var_declaration"
        supported = (
            target is not None
            and len(names) == 1
            and operator in {"=", ":="}
        )
        return _Write(names, right, is_declaration, supported)

    if node.type in _UPDATE_TYPES:
        target = node.child_by_field_name("argument") or node.child_by_field_name("left")
        if target is None and node.named_children:
            target = node.named_children[0]
        return _Write(_target_names(target, adapter), None, False, False)
    return None


@dataclass
class _Scope:
    parent: _Scope | None
    is_function: bool = False
    values: dict[str, AbstractValue] = field(default_factory=dict)
    immutable: set[str] = field(default_factory=set)
    uninitialized: set[str] = field(default_factory=set)
    maybe_uninitialized: set[str] = field(default_factory=set)
    parameters: set[str] = field(default_factory=set)
    unused_assignments: dict[tuple[int, str], _PendingAssignment] = field(default_factory=dict)
    unused_tracking_reliable: bool = True

    def nearest_function(self) -> _Scope | None:
        current: _Scope | None = self
        while current is not None:
            if current.is_function:
                return current
            current = current.parent
        return None

    def owner(self, name: str) -> _Scope | None:
        current: _Scope | None = self
        while current is not None:
            if name in current.values:
                return current
            if current.is_function:
                return None
            current = current.parent
        return None

    def lookup(self, name: str) -> AbstractValue:
        owner = self.owner(name)
        return owner.values[name] if owner is not None else UNKNOWN

    def bind(self, name: str, value: AbstractValue = UNKNOWN, immutable: bool = False) -> None:
        self.values[name] = value
        self.uninitialized.discard(name)
        self.maybe_uninitialized.discard(name)
        if immutable:
            self.immutable.add(name)
        else:
            self.immutable.discard(name)

    def assign(self, name: str, value: AbstractValue) -> None:
        owner = self.owner(name) or self
        was_uninitialized = name in owner.uninitialized
        owner.values[name] = (
            UNKNOWN
            if name in owner.immutable and not was_uninitialized
            else value
        )
        owner.uninitialized.discard(name)
        owner.maybe_uninitialized.discard(name)

    def mark_uninitialized(self, name: str) -> None:
        self.uninitialized.add(name)
        self.maybe_uninitialized.discard(name)

    def mark_initialized(self, name: str) -> None:
        self.uninitialized.discard(name)
        self.maybe_uninitialized.discard(name)

    def mark_maybe_uninitialized(self, name: str) -> None:
        self.uninitialized.discard(name)
        self.maybe_uninitialized.add(name)

    def is_uninitialized(self, name: str) -> bool:
        owner = self.owner(name)
        return owner is not None and name in owner.uninitialized

    def is_maybe_uninitialized(self, name: str) -> bool:
        owner = self.owner(name)
        return owner is not None and name in owner.maybe_uninitialized

    def forget_initialization(self, name: str) -> None:
        self.uninitialized.discard(name)
        self.maybe_uninitialized.discard(name)

    def invalidate(self, names: list[str]) -> None:
        for name in names:
            owner = self.owner(name)
            if owner is not None:
                owner.values[name] = UNKNOWN

    def invalidate_visible(self) -> None:
        current: _Scope | None = self
        while current is not None:
            for name in current.values:
                current.values[name] = UNKNOWN
            if current.is_function:
                break
            current = current.parent


@dataclass(frozen=True)
class _PendingAssignment:
    name: str
    target: Node


class _ValueTracker:
    def __init__(
        self,
        language: str,
        adapter: _LanguageAdapter,
        *,
        include_unused_assignments: bool = False,
    ) -> None:
        self.language = language
        self.adapter = adapter
        self.include_unused_assignments = include_unused_assignments
        self.issues: list[Issue] = []
        self.reported: set[tuple[int, int]] = set()
        self.reported_conditions: set[tuple[int, int]] = set()
        self.reported_uninitialized: set[tuple[int, int]] = set()

    def analyze(self, root: Node) -> list[Issue]:
        root_scope = _Scope(parent=None)
        self._predeclare(root, root_scope)
        self._process_children(root, root_scope)
        return self.issues

    def _parameter_names(self, function: Node) -> list[str]:
        body = function.child_by_field_name("body")
        names: list[str] = []

        def visit(node: Node) -> None:
            if node is body:
                return
            if "parameter" in node.type.lower():
                names.extend(_target_names(node, self.adapter))
                return
            if node.type in self.adapter.function_types and node is not function:
                return
            for child in node.named_children:
                visit(child)

        visit(function)
        return list(dict.fromkeys(names))

    def _predeclare(self, node: Node, scope: _Scope) -> None:
        def visit(current: Node, is_root: bool = False) -> None:
            if not is_root and (
                current.type in self.adapter.function_types
                or current.type in self.adapter.block_types
                or current.type in self.adapter.control_types
            ):
                return
            write = _extract_write(current, self.language, self.adapter)
            if write is not None:
                should_predeclare = write.declaration or (
                    self.adapter.function_scoped_assignments
                    and current.type in self.adapter.assignment_types
                )
                target_scope = (
                    scope.nearest_function()
                    if write.function_scoped
                    else scope
                )
                if should_predeclare and target_scope is scope:
                    for name in write.names:
                        scope.bind(name, UNKNOWN, write.immutable)
            for child in current.named_children:
                visit(child)

        if scope.is_function:
            for name in self._parameter_names(node):
                scope.bind(name)
                scope.parameters.add(name)
        visit(node, is_root=True)

    def _process_function(self, node: Node, parent_scope: _Scope | None = None) -> None:
        if self.include_unused_assignments and parent_scope is not None:
            self._disable_unused_tracking(parent_scope)
        function_scope = _Scope(parent=None, is_function=True)
        self._predeclare(node, function_scope)
        self._process_children(node, function_scope)
        if self.include_unused_assignments and function_scope.unused_tracking_reliable:
            for pending in function_scope.unused_assignments.values():
                self._report_unused_assignment(pending, overwritten=False)

    def _process_block(self, node: Node, parent_scope: _Scope) -> None:
        block_scope = _Scope(parent=parent_scope)
        self._predeclare(node, block_scope)
        self._process_children(node, block_scope)

    def _contains_call(self, node: Node) -> bool:
        def visit(candidate: Node, is_root: bool = False) -> bool:
            if (
                not is_root
                and candidate.type in self.adapter.function_types
            ):
                return False
            if candidate.type in self.adapter.call_types:
                return True
            return any(visit(child) for child in candidate.named_children)

        return visit(node, is_root=True)

    def _contains_side_effect(self, node: Node) -> bool:
        def visit(candidate: Node, is_root: bool = False) -> bool:
            if (
                not is_root
                and candidate.type in self.adapter.function_types
            ):
                return False
            if (
                candidate.type in self.adapter.call_types
                or candidate.type in _SIDE_EFFECT_READ_TYPES
            ):
                return True
            return any(visit(child) for child in candidate.named_children)

        return visit(node, is_root=True)

    def _contains_write(self, node: Node) -> bool:
        def visit(candidate: Node, is_root: bool = False) -> bool:
            if (
                not is_root
                and candidate.type in self.adapter.function_types
            ):
                return False
            if (
                not is_root
                and _extract_write(candidate, self.language, self.adapter) is not None
            ):
                return True
            return any(visit(child) for child in candidate.named_children)

        return visit(node, is_root=True)

    def _has_side_effect_inside_division(self, node: Node) -> bool:
        def visit(candidate: Node, is_root: bool = False) -> bool:
            if not is_root and candidate.type in self.adapter.function_types:
                return False
            if not is_root and (
                candidate.type in self.adapter.call_types
                or candidate.type in _SIDE_EFFECT_READ_TYPES
                or _extract_write(candidate, self.language, self.adapter) is not None
            ):
                return True
            return any(visit(child) for child in candidate.named_children)

        return visit(node, is_root=True)

    def _check_uninitialized_reads(self, node: Node, scope: _Scope) -> None:
        if (
            self.language not in _UNINITIALIZED_READ_LANGUAGES
            or scope.nearest_function() is None
        ):
            return

        def visit(candidate: Node, is_root: bool = False) -> None:
            if not is_root and candidate.type in self.adapter.function_types:
                return
            if candidate.type in self.adapter.identifier_types:
                name = candidate.text.decode("utf-8")
                parent = candidate.parent
                if parent is not None and parent.type in _SIDE_EFFECT_READ_TYPES:
                    base = next(
                        (
                            parent.child_by_field_name(field_name)
                            for field_name in ("object", "argument", "value")
                            if parent.child_by_field_name(field_name) is not None
                        ),
                        parent.named_children[0] if parent.named_children else None,
                    )
                    if base is not candidate:
                        return
                key = (candidate.start_byte, candidate.end_byte)
                definitely_uninitialized = scope.is_uninitialized(name)
                maybe_uninitialized = scope.is_maybe_uninitialized(name)
                if (
                    (definitely_uninitialized or maybe_uninitialized)
                    and key not in self.reported_uninitialized
                ):
                    self.reported_uninitialized.add(key)
                    severity = (
                        Severity.error
                        if definitely_uninitialized
                        else Severity.warning
                    )
                    title = (
                        "Use of uninitialized variable"
                        if definitely_uninitialized
                        else "Variable may be uninitialized"
                    )
                    description = (
                        f"The local variable '{name}' is read before it is initialized."
                        if definitely_uninitialized
                        else (
                            f"The local variable '{name}' is not initialized on "
                            "every reachable path to this read."
                        )
                    )
                    self.issues.append(Issue(
                        category=Category.correctness,
                        severity=severity,
                        title=title,
                        description=description,
                        recommendation=(
                            "Assign a value to the local variable before reading it."
                        ),
                        line=candidate.start_point.row + 1,
                        column=candidate.start_point.column + 1,
                        source="tree_sitter_value_tracking",
                    ))
                return
            for child in candidate.named_children:
                visit(child)

        visit(node, is_root=True)

    def _disable_unused_tracking(self, scope: _Scope) -> None:
        if not self.include_unused_assignments:
            return
        function_scope = scope.nearest_function()
        if function_scope is not None:
            function_scope.unused_tracking_reliable = False
            function_scope.unused_assignments.clear()

    def _check_unused_assignment_reads(self, node: Node, scope: _Scope) -> None:
        if (
            not self.include_unused_assignments
            or self.language not in _UNUSED_ASSIGNMENT_LANGUAGES
            or scope.nearest_function() is None
        ):
            return

        def visit(candidate: Node, is_root: bool = False) -> None:
            if not is_root and candidate.type in self.adapter.function_types:
                return
            if candidate.type in self.adapter.identifier_types:
                name = candidate.text.decode("utf-8")
                parent = candidate.parent
                if parent is not None and parent.type in _SIDE_EFFECT_READ_TYPES:
                    base = next(
                        (
                            parent.child_by_field_name(field_name)
                            for field_name in ("object", "argument", "value")
                            if parent.child_by_field_name(field_name) is not None
                        ),
                        parent.named_children[0] if parent.named_children else None,
                    )
                    if base is not candidate:
                        return
                owner = scope.owner(name)
                function_scope = scope.nearest_function()
                if owner is not None and function_scope is not None:
                    function_scope.unused_assignments.pop((id(owner), name), None)
                return
            for child in candidate.named_children:
                visit(child)

        visit(node, is_root=True)

    def _write_target(self, node: Node, name: str) -> Node | None:
        if node.type in self.adapter.declaration_types:
            target = _declaration_target(node, self.adapter)
        else:
            target = node.child_by_field_name("left")
            if target is None and node.named_children:
                target = node.named_children[0]
            target = _unwrap_target(target, self.adapter)
        return next(
            (
                candidate
                for candidate in _walk(target)
                if candidate.type in self.adapter.identifier_types
                and candidate.text.decode("utf-8") == name
            ),
            None,
        ) if target is not None else None

    def _report_unused_assignment(
        self,
        pending: _PendingAssignment,
        *,
        overwritten: bool,
    ) -> None:
        if overwritten:
            description = (
                f"The value assigned to local variable '{pending.name}' is "
                "overwritten before it is read."
            )
        else:
            description = (
                f"The value assigned to local variable '{pending.name}' is not "
                "read before its scope ends."
            )
        self.issues.append(Issue(
            category=Category.unused,
            severity=Severity.warning,
            title="Assigned value is never used",
            description=description,
            recommendation="Remove the redundant assignment or use its value.",
            line=pending.target.start_point.row + 1,
            column=pending.target.start_point.column + 1,
            source="tree_sitter_value_tracking",
        ))

    def _track_unused_assignment(
        self,
        node: Node,
        scope: _Scope,
        name: str,
    ) -> None:
        if (
            not self.include_unused_assignments
            or self.language not in _UNUSED_ASSIGNMENT_LANGUAGES
        ):
            return
        function_scope = scope.nearest_function()
        owner = scope.owner(name)
        target = self._write_target(node, name)
        if (
            function_scope is None
            or not function_scope.unused_tracking_reliable
            or owner is None
            or (owner.is_function and name in owner.parameters)
            or target is None
        ):
            return
        key = (id(owner), name)
        previous = function_scope.unused_assignments.pop(key, None)
        if previous is not None:
            self._report_unused_assignment(previous, overwritten=True)
        function_scope.unused_assignments[key] = _PendingAssignment(name, target)

    def _forget_conditional_initialization(self, node: Node, scope: _Scope) -> None:
        def visit(candidate: Node, is_root: bool = False) -> None:
            if not is_root and candidate.type in self.adapter.function_types:
                return
            write = _extract_write(candidate, self.language, self.adapter)
            if write is not None:
                for name in write.names:
                    owner = scope.owner(name)
                    if owner is not None:
                        owner.forget_initialization(name)
            for child in candidate.named_children:
                visit(child)

        visit(node, is_root=True)

    def _clone_scope(
        self,
        scope: _Scope,
        copies: dict[int, _Scope],
    ) -> _Scope:
        parent = self._clone_scope(scope.parent, copies) if scope.parent is not None else None
        copied = _Scope(
            parent=parent,
            is_function=scope.is_function,
            values=dict(scope.values),
            immutable=set(scope.immutable),
            uninitialized=set(scope.uninitialized),
            maybe_uninitialized=set(scope.maybe_uninitialized),
            parameters=set(scope.parameters),
            unused_assignments=dict(scope.unused_assignments),
            unused_tracking_reliable=scope.unused_tracking_reliable,
        )
        copies[id(scope)] = copied
        return copied

    def _branch_has_nested_control(self, node: Node) -> bool:
        return any(
            candidate is not node
            and (
                candidate.type in self.adapter.control_types
                or candidate.type in self.adapter.function_types
            )
            for candidate in _walk(node)
        )

    def _branch_has_unsupported_write(self, node: Node) -> bool:
        for candidate in _walk(node):
            write = _extract_write(candidate, self.language, self.adapter)
            if write is not None and (not write.supported or len(write.names) != 1):
                return True
        return False

    def _branch_returns(self, node: Node) -> bool:
        if node.type in {"return_statement", "return_expression"}:
            return True
        if node.type == "jump_expression":
            return bool(node.children) and node.children[0].text == b"return"
        if node.type in self.adapter.control_types or node.type in self.adapter.function_types:
            return False
        wrappers = self.adapter.block_types | {
            "control_structure_body",
            "else_clause",
            "expression_statement",
            "statement_list",
            "statements",
        }
        if node.type not in wrappers or not node.named_children:
            return False
        return self._branch_returns(node.named_children[-1])

    def _process_if_branch(self, node: Node, scope: _Scope) -> None:
        if node.type == "else_clause":
            for child in node.named_children:
                self._process_if_branch(child, scope)
            return
        if node.type == "control_structure_body":
            for child in node.named_children:
                self._process_node(child, scope)
            return
        self._process_node(node, scope)

    def _merge_scope_states(
        self,
        scope: _Scope,
        branches: list[dict[int, _Scope]],
    ) -> None:
        visible_scopes: list[_Scope] = []
        current: _Scope | None = scope
        while current is not None:
            visible_scopes.append(current)
            if current.is_function:
                break
            current = current.parent

        for owner in visible_scopes:
            for name in owner.values:
                branch_owners = [copies[id(owner)] for copies in branches]
                states = [
                    (
                        name in branch_owner.uninitialized,
                        name in branch_owner.maybe_uninitialized,
                    )
                    for branch_owner in branch_owners
                ]
                if all(definite for definite, _ in states):
                    owner.mark_uninitialized(name)
                elif any(definite or maybe for definite, maybe in states):
                    owner.mark_maybe_uninitialized(name)
                else:
                    owner.mark_initialized(name)

                if any(definite or maybe for definite, maybe in states):
                    owner.values[name] = UNKNOWN
                    continue
                branch_values = [branch_owner.values[name] for branch_owner in branch_owners]
                if self.language not in _BRANCH_VALUE_LANGUAGES:
                    original_value = owner.values[name]
                    owner.values[name] = (
                        original_value
                        if all(value == original_value for value in branch_values)
                        else UNKNOWN
                    )
                    continue
                owner.values[name] = (
                    branch_values[0]
                    if all(value == branch_values[0] for value in branch_values[1:])
                    else UNKNOWN
                )

    def _merge_simple_if(self, node: Node, scope: _Scope) -> bool:
        if (
            self.language not in _BRANCH_MERGE_LANGUAGES
            or node.type not in _SIMPLE_IF_TYPES.get(self.language, set())
        ):
            return False
        condition = node.child_by_field_name("condition")
        consequence = node.child_by_field_name("consequence")
        alternative = node.child_by_field_name("alternative")
        if (
            condition is None
            or consequence is None
            or self._contains_side_effect(condition)
            or self._contains_write(condition)
        ):
            return False
        known_condition = self._constant_condition_result(node, scope)
        if known_condition is None:
            branches = [consequence]
            if alternative is not None:
                branches.append(alternative)
        else:
            branches = [
                consequence if known_condition[1] else alternative
            ]
            branches = [branch for branch in branches if branch is not None]
        if any(
            self._branch_has_nested_control(branch)
            or self._branch_has_unsupported_write(branch)
            or self._contains_side_effect(branch)
            for branch in branches
        ):
            return False

        fallthrough_states: list[dict[int, _Scope]] = []
        for branch in branches:
            copies: dict[int, _Scope] = {}
            branch_scope = self._clone_scope(scope, copies)
            self._process_if_branch(branch, branch_scope)
            if not self._branch_returns(branch):
                fallthrough_states.append(copies)

        has_implicit_branch = (
            alternative is None
            and (
                known_condition is None
                or not known_condition[1]
            )
        )
        if has_implicit_branch:
            copies = {}
            self._clone_scope(scope, copies)
            fallthrough_states.append(copies)
        if not fallthrough_states:
            for owner in self._scope_chain(scope):
                for name in owner.values:
                    owner.values[name] = UNKNOWN
                    owner.forget_initialization(name)
            return True
        self._merge_scope_states(scope, fallthrough_states)
        return True

    def _scope_chain(self, scope: _Scope) -> list[_Scope]:
        chain: list[_Scope] = []
        current: _Scope | None = scope
        while current is not None:
            chain.append(current)
            if current.is_function:
                break
            current = current.parent
        return chain

    def _simple_expression_name(self, node: Node | None) -> str | None:
        while (
            node is not None
            and node.type in {
                "expression_list",
                "parenthesized_expression",
                "parenthesized_statements",
                "tuple_expression",
            }
            and len(node.named_children) == 1
        ):
            node = node.named_children[0]
        if node is not None and node.type in self.adapter.identifier_types:
            return node.text.decode("utf-8")
        return None

    def _division_operator(self, node: Node) -> str | None:
        if len(node.named_children) < 2:
            return None
        operators = {
            child.text.decode("utf-8")
            for child in node.children
            if not child.is_named and child.text in {b"/", b"//", b"%"}
        }
        if self.language != "python":
            operators.discard("//")
        return next(iter(operators)) if len(operators) == 1 else None

    def _unwrap_condition(self, node: Node | None) -> Node | None:
        while node is not None and node.type in _CONDITION_WRAPPER_TYPES:
            if len(node.named_children) != 1:
                return None
            node = node.named_children[0]
        return node

    def _comparison_parts(
        self,
        node: Node,
    ) -> tuple[Node, Node, str] | None:
        if node.type not in _COMPARISON_NODE_TYPES.get(self.language, set()):
            return None
        operands = node.named_children
        operators = [
            child.text.decode("utf-8")
            for child in node.children
            if not child.is_named
            and child.text.decode("utf-8") in _COMPARISON_OPERATORS
        ]
        if len(operands) != 2 or len(operators) != 1:
            return None
        return operands[0], operands[1], operators[0]

    def _condition_operand_value(
        self,
        node: Node,
        scope: _Scope,
    ) -> tuple[AbstractValue, str | None]:
        name = self._simple_expression_name(node)
        if name is not None:
            if self.language not in _VARIABLE_COMPARISON_LANGUAGES:
                return UNKNOWN, name
            return scope.lookup(name), name
        return evaluate_numeric_expression(node, self.language), None

    def _condition_expression(self, node: Node) -> Node | None:
        condition = node.child_by_field_name("condition")
        if condition is not None:
            return self._unwrap_condition(condition)

        candidates = [
            child
            for child in node.named_children
            if (
                (unwrapped := self._unwrap_condition(child)) is not None
                and self._comparison_parts(unwrapped) is not None
            )
        ]
        if len(candidates) != 1:
            return None
        return self._unwrap_condition(candidates[0])

    def _constant_condition_result(
        self,
        node: Node,
        scope: _Scope,
    ) -> tuple[Node, bool] | None:
        if node.type not in _CONDITION_STATEMENT_TYPES.get(self.language, set()):
            return None
        condition = self._condition_expression(node)
        if (
            condition is None
            or self._contains_side_effect(condition)
            or self._contains_write(condition)
        ):
            return None
        parts = self._comparison_parts(condition)
        if parts is None:
            return None
        left, right, operator = parts
        left_value, left_name = self._condition_operand_value(left, scope)
        right_value, right_name = self._condition_operand_value(right, scope)
        if self.language in {"java", "kotlin"} and operator in {"==", "!="}:
            if left_name is not None and right_name is not None:
                return None
        if self.language in {"go", "kotlin", "rust"}:
            if left_name is not None and right_name is not None:
                return None
        result = compare_numeric_values(
            left_value,
            right_value,
            operator,
            self.language,
        )
        if result is None:
            return None
        return condition, result

    def _check_constant_condition(self, node: Node, scope: _Scope) -> None:
        evaluated = self._constant_condition_result(node, scope)
        if evaluated is None:
            return
        condition, result = evaluated
        key = (condition.start_byte, condition.end_byte)
        if key in self.reported_conditions:
            return
        self.reported_conditions.add(key)
        truth = "true" if result else "false"
        self.issues.append(Issue(
            category=Category.correctness,
            severity=Severity.warning,
            title=f"Condition is always {truth}",
            description=(
                f"This numeric comparison evaluates to {truth} using exact "
                "literal or straight-line variable values."
            ),
            recommendation=(
                "Replace the constant comparison with the intended branch or a "
                "condition based on runtime values."
            ),
            line=condition.start_point.row + 1,
            column=condition.start_point.column + 1,
            source="tree_sitter_value_tracking",
        ))

    def _check_division(self, node: Node, scope: _Scope) -> None:
        operator = self._division_operator(node)
        if operator is None:
            return
        left = node.child_by_field_name("left")
        if left is None and node.named_children:
            left = node.named_children[0]
        if (
            self.language in OPERATOR_OVERLOAD_LANGUAGES
            and not is_confidently_numeric_operand(self.language, left)
            and not (
                (left_name := self._simple_expression_name(left)) is not None
                and not isinstance(scope.lookup(left_name), Unknown)
            )
        ):
            return
        if self._has_side_effect_inside_division(node):
            scope.invalidate_visible()
            return
        divisor = node.child_by_field_name("right")
        if divisor is None:
            divisor = node.named_children[-1]
        name = self._simple_expression_name(divisor)
        if name is None or not is_known_zero(scope.lookup(name)):
            return
        key = (node.start_byte, node.end_byte)
        if key in self.reported:
            return
        self.reported.add(key)
        operation = "remainder" if operator == "%" else "division"
        self.issues.append(Issue(
            category=Category.correctness,
            severity=Severity.warning,
            title="Division or remainder by variable known to be zero",
            description=(
                f"The divisor variable '{name}' is definitely zero at this "
                f"{operation} expression according to straight-line assignments."
            ),
            recommendation="Assign a nonzero value or guard the operation before using this divisor.",
            line=node.start_point.row + 1,
            column=node.start_point.column + 1,
            source="tree_sitter_value_tracking",
        ))

    def _process_write(self, node: Node, scope: _Scope) -> None:
        write = _extract_write(node, self.language, self.adapter)
        if write is None:
            return
        if write.value is not None:
            self._check_unused_assignment_reads(write.value, scope)
            self._check_uninitialized_reads(write.value, scope)
        if not write.supported or len(write.names) != 1:
            self._disable_unused_tracking(scope)
            if write.names:
                scope.invalidate(write.names)
            else:
                scope.invalidate_visible()
            return

        name = write.names[0]
        source_name = self._simple_expression_name(write.value)
        has_side_effect = (
            write.value is not None and self._contains_side_effect(write.value)
        )
        has_write = write.value is not None and self._contains_write(write.value)
        if has_side_effect:
            self._disable_unused_tracking(scope)
            scope.invalidate_visible()
            value = UNKNOWN
        elif has_write:
            self._disable_unused_tracking(scope)
            scope.invalidate_visible()
            value = UNKNOWN
        elif source_name is not None:
            source_value = scope.lookup(source_name)
            if is_known_zero(source_value):
                value = source_value
            else:
                scope.invalidate_visible()
                value = UNKNOWN
        elif write.value is None:
            value = UNKNOWN
        else:
            self._process_node(write.value, scope)
            value = evaluate_numeric_expression(write.value, self.language)

        target_scope = (
            scope.nearest_function()
            if write.function_scoped
            else scope
        )
        if target_scope is None:
            target_scope = scope
        if write.declaration:
            target_scope.bind(name, value, write.immutable)
            if (
                self.language in _UNINITIALIZED_READ_LANGUAGES
                and target_scope.nearest_function() is not None
                and write.value is None
            ):
                target_scope.mark_uninitialized(name)
        else:
            target_scope.assign(name, value)

        if write.value is not None and not has_side_effect and not has_write:
            self._track_unused_assignment(node, target_scope, name)

    def _process_c_declaration(self, node: Node, scope: _Scope) -> None:
        for declarator in node.named_children:
            target = _declaration_target(declarator, self.adapter)
            names = _target_names(target, self.adapter) if target is not None else []
            if len(names) != 1:
                continue
            if _initializer(declarator) is None:
                if scope.nearest_function() is not None:
                    name = names[0]
                    scope.bind(name)
                    scope.mark_uninitialized(name)
            elif declarator.type in self.adapter.declaration_types:
                self._process_node(declarator, scope)

    def _process_children(self, node: Node, scope: _Scope) -> None:
        for child in node.named_children:
            self._process_node(child, scope)

    def _process_node(self, node: Node, scope: _Scope) -> None:
        if node.type in self.adapter.function_types:
            self._process_function(node, scope)
            return

        if node.type in self.adapter.control_types:
            self._disable_unused_tracking(scope)
            condition = node.child_by_field_name("condition")
            if condition is not None:
                self._check_uninitialized_reads(condition, scope)
            self._check_constant_condition(node, scope)
            if self._merge_simple_if(node, scope):
                return
            self._forget_conditional_initialization(node, scope)
            scope.invalidate_visible()
            return

        if node.type in self.adapter.block_types:
            self._process_block(node, scope)
            return

        if (
            node.type == "expression_statement"
            and len(node.named_children) == 1
            and node.named_children[0].type in self.adapter.control_types
        ):
            self._process_node(node.named_children[0], scope)
            return

        if self.language == "c" and node.type == "declaration":
            self._process_c_declaration(node, scope)
            return

        if _extract_write(node, self.language, self.adapter) is not None:
            self._process_write(node, scope)
            return

        if self._division_operator(node) is not None:
            self._check_division(node, scope)
            if self._has_side_effect_inside_division(node):
                return

        if self._contains_side_effect(node):
            self._disable_unused_tracking(scope)
            scope.invalidate_visible()

        nested_writes = [
            candidate
            for candidate in _walk(node)
            if candidate is not node
            and _extract_write(candidate, self.language, self.adapter) is not None
        ]
        if (
            nested_writes
            and node.type not in _DECLARATION_CONTAINERS
            and node.type not in _STRUCTURAL_CONTAINERS
        ):
            direct_expression_assignment = (
                node.type == "expression_statement"
                and len(node.named_children) == 1
                and _extract_write(
                    node.named_children[0],
                    self.language,
                    self.adapter,
                ) is not None
            )
            if not direct_expression_assignment:
                scope.invalidate_visible()
                return

        if (
            not nested_writes
            and node.type not in _DECLARATION_CONTAINERS
            and node.type not in _STRUCTURAL_CONTAINERS
        ):
            self._check_unused_assignment_reads(node, scope)
            self._check_uninitialized_reads(node, scope)

        for child in node.named_children:
            self._process_node(child, scope)


def analyze_tree_sitter_value_tracking(
    language: str,
    code: str,
    *,
    include_unused_assignments: bool = False,
) -> list[Issue]:
    """Track numeric values, optionally including conservative unused assignments."""
    normalized = canonical_language(language)
    adapter = _ADAPTERS.get(normalized or "")
    if adapter is None:
        return []
    tree = _parse_source(normalized, code)
    if tree is None or tree.root_node.has_error:
        return []
    return _ValueTracker(
        normalized,
        adapter,
        include_unused_assignments=include_unused_assignments,
    ).analyze(tree.root_node)
