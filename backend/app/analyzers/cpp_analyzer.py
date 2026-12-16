"""
Static code analyzer for C++ source code using Tree-sitter.

Performs reliable, language-appropriate semantic and correctness checks across
real-world C++ programs without hardcoding variable names or line numbers:
  1. Out-of-bounds array and container access (fixed-size arrays, std::array, negative indices)
  2. Off-by-one loop conditions on containers and arrays
  3. Null pointer dereferences (nullptr, NULL, 0) and null arguments
  4. Assignments in conditions (e.g. if (x = 0))
  5. Uninitialized primitive variable usage
  6. Missing return paths in non-void functions
  7. Empty container element access (front, back, operator[], pop)
  8. Returning references or pointers to local variables
  9. Potential division by zero (including unguarded container.size() divisors)
 10. Reversed arithmetic updates that contradict a relational branch guard
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from tree_sitter import Node

from app.analyzers.base import Category, Issue, Severity
from app.analyzers.finding_identity import finding_identity
from app.analyzers.language_analyzer import _parse_source

_SOURCE_NAME = "tree_sitter"

_PRIMITIVE_TYPE_NAMES = frozenset({
    "int", "short", "long", "char", "float", "double", "bool",
    "signed", "unsigned", "size_t", "ssize_t", "int8_t", "int16_t",
    "int32_t", "int64_t", "uint8_t", "uint16_t", "uint32_t", "uint64_t",
    "wchar_t", "char16_t", "char32_t", "ptrdiff_t", "intptr_t", "uintptr_t",
})

_CONTAINER_TYPE_NAMES = frozenset({
    "vector", "string", "deque", "list", "forward_list", "set", "unordered_set",
    "map", "unordered_map", "multiset", "multimap", "queue", "stack", "priority_queue",
})

_INTEGER_TYPE_NAMES = _PRIMITIVE_TYPE_NAMES - {"bool", "float", "double"}

_MODIFYING_CONTAINER_METHODS = frozenset({
    "push_back", "emplace_back", "push_front", "emplace_front", "push", "emplace",
    "insert", "insert_or_assign", "emplace_hint", "assign", "resize", "swap",
    "append", "push",
})

_ACCESS_EMPTY_METHODS = frozenset({
    "front", "back", "top", "pop_back", "pop_front", "pop",
})


def _node_text(node: Node | None) -> str:
    if node is None:
        return ""
    return node.text.decode("utf-8", errors="ignore")


def _is_null_node(node: Node | None) -> bool:
    if node is None:
        return False
    text = _node_text(node).strip()
    return text in {"nullptr", "NULL", "0", "nullptr_t"} or node.type in {"null", "nullptr"}


def _unwrap_parentheses(node: Node | None) -> Node | None:
    while node is not None and node.type in {
        "parenthesized_expression",
        "parenthesized",
        "condition_clause",
    }:
        named = [c for c in node.children if c.is_named]
        if len(named) == 1:
            node = named[0]
        else:
            break
    return node


def _extract_array_size(declarator: Node) -> tuple[str, int | None] | None:
    """Extract name and size from an array_declarator, e.g. int arr[10]."""
    if declarator.type == "array_declarator":
        ident_node = declarator.child_by_field_name("declarator")
        if ident_node is None:
            for child in declarator.children:
                if child.type == "identifier":
                    ident_node = child
                    break
        name = _node_text(ident_node)
        size_node = declarator.child_by_field_name("size")
        if size_node is None:
            for child in declarator.children:
                if child.type == "number_literal":
                    size_node = child
                    break
        size = None
        if size_node:
            try:
                size = int(_node_text(size_node), 0)
            except ValueError:
                pass
        return name, size
    return None


def _extract_std_array_info(node: Node) -> tuple[str, int | None] | None:
    """Extract name and size from std::array<T, N> a;"""
    type_node = node.child_by_field_name("type")
    if type_node is None:
        return None
    type_text = _node_text(type_node)
    if "array<" in type_text:
        size = None
        for child in _walk(type_node):
            if child.type == "number_literal":
                try:
                    size = int(_node_text(child), 0)
                    break
                except ValueError:
                    pass
        declarator = node.child_by_field_name("declarator")
        if declarator is None:
            for child in node.children:
                if child.type == "identifier":
                    declarator = child
                    break
        name = _node_text(declarator)
        if name and size is not None:
            return name, size
    return None


def _extract_container_declaration(node: Node) -> tuple[str, str, bool] | None:
    """
    Extract (var_name, container_type, is_empty_init) from a declaration.
    Returns e.g. ("v", "vector", True) for `std::vector<int> v;`.
    """
    type_node = node.child_by_field_name("type")
    if type_node is None:
        return None
    type_text = _node_text(type_node)
    matched_type = None
    for ctype in _CONTAINER_TYPE_NAMES:
        if re.search(r"\b" + ctype + r"\s*<", type_text):
            matched_type = ctype
            break
    if not matched_type:
        return None

    for child in node.children:
        if child.type == "identifier":
            return _node_text(child), matched_type, True
        if child.type == "init_declarator":
            decl = child.child_by_field_name("declarator")
            name = _node_text(decl)
            val = child.child_by_field_name("value")
            has_args = val is not None or any(
                c.type in {"argument_list", "initializer_list"} for c in child.children
            )
            return name, matched_type, not has_args
    return None


def _standard_container_type(type_node: Node | None) -> str | None:
    type_text = _node_text(type_node)
    for container_type in _CONTAINER_TYPE_NAMES:
        if re.search(
            r"(?<![\w:])(?:::)?std\s*::\s*"
            + container_type
            + r"\b(?=\s*<|\s|&|>|$)",
            type_text,
        ):
            return container_type
    return None


def _declared_name(declarator: Node | None) -> str:
    identifiers = [child for child in _walk(declarator)] if declarator else []
    return _node_text(identifiers[-1]) if identifiers else ""


def _parse_integer_literal(node: Node | None) -> int | None:
    if node is None or node.type != "number_literal":
        return None
    match = re.fullmatch(
        r"(0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)(?:[uUlL]*)",
        _node_text(node).strip(),
    )
    if not match:
        return None
    literal = match.group(1)
    if literal.lower().startswith("0x"):
        return int(literal, 16)
    if len(literal) > 1 and literal.startswith("0"):
        return int(literal, 8)
    return int(literal, 10)


def _is_integer_type(type_node: Node | None) -> bool:
    type_text = _node_text(type_node)
    if "*" in type_text or "&" in type_text:
        return False
    tokens = re.findall(r"[A-Za-z_]\w*", type_text)
    return any(token in _INTEGER_TYPE_NAMES for token in tokens)


def _walk(node: Node):
    if node is None:
        return
    yield node
    for child in node.children:
        yield from _walk(child)


def _is_primitive_or_pointer(type_node: Node | None) -> bool:
    if type_node is None:
        return False
    text = _node_text(type_node).strip()
    if "*" in text:
        return True
    non_template = re.sub(r"<[^>]*>", "", text).strip()
    non_template = re.sub(r"\b\w+::", "", non_template).strip()
    tokens = non_template.split()
    qualifiers = {"const", "volatile", "constexpr", "static", "register", "inline", "struct", "class"}
    base_tokens = [t for t in tokens if t not in qualifiers]
    if not base_tokens:
        return False
    return any(tok in _PRIMITIVE_TYPE_NAMES for tok in base_tokens)


def _cpp_variable_name(declarator: Node | None) -> str:
    if declarator is None:
        return ""
    names = [
        node for node in _walk(declarator)
        if node.type in {"identifier", "field_identifier"}
    ]
    return _node_text(names[-1]) if names else ""


def _is_numeric_scalar_declaration(type_node: Node | None, declarator: Node | None) -> bool:
    if type_node is None or declarator is None:
        return False
    if type_node.type in {"primitive_type", "sized_type_specifier"}:
        type_tokens = set(re.findall(r"[A-Za-z_]\w*", _node_text(type_node)))
        is_numeric = bool(type_tokens.intersection(_PRIMITIVE_TYPE_NAMES - {"bool"}))
    elif type_node.type in {"type_identifier", "qualified_identifier"}:
        type_name = re.sub(r"\s+", "", _node_text(type_node))
        if type_name.startswith("std::"):
            type_name = type_name[len("std::"):]
        is_numeric = type_name in (_PRIMITIVE_TYPE_NAMES - {"bool"})
    else:
        return False
    if not is_numeric:
        return False
    return not any(
        node.type in {"array_declarator", "pointer_declarator", "reference_declarator"}
        for node in _walk(declarator)
    )


def _cpp_function_scope_nodes(function: Node) -> list[Node]:
    result = []
    pending = [function]
    while pending:
        current = pending.pop()
        result.append(current)
        if current is not function and current.type in {
            "class_specifier", "function_definition", "lambda_expression",
        }:
            continue
        pending.extend(reversed(current.named_children))
    return result


class _CppVisitor:
    def __init__(self, code: str) -> None:
        self.code = code
        self.lines = code.splitlines()
        self.issues: list[Issue] = []

    def _add_issue(
        self,
        node: Node,
        title: str,
        description: str,
        recommendation: str,
        severity: Severity = Severity.error,
        category: Category = Category.correctness,
    ) -> None:
        line = node.start_point.row + 1
        col = node.start_point.column + 1
        issue = Issue(
            category=category,
            severity=severity,
            title=title,
            description=description,
            recommendation=recommendation,
            line=line,
            column=col,
            source=_SOURCE_NAME,
        )
        identity = finding_identity(issue)
        if identity is not None and any(
            finding_identity(existing) == identity
            for existing in self.issues
        ):
            return
        self.issues.append(issue)

    def analyze(self, root: Node) -> list[Issue]:
        self._check_assignments_in_conditions(root)
        self._check_guarded_difference_updates(root)
        self._check_functions(root)
        self._check_negative_subscripts(root)
        return self.issues

    def _numeric_variables_in_function(self, function: Node, root: Node) -> set[str]:
        variable_kinds: dict[str, bool | None] = {}

        def record(name: str, type_node: Node | None, declarator: Node | None) -> None:
            if not name:
                return
            numeric = _is_numeric_scalar_declaration(type_node, declarator)
            if name in variable_kinds and variable_kinds[name] != numeric:
                variable_kinds[name] = None
            else:
                variable_kinds[name] = numeric

        for node in _cpp_function_scope_nodes(function):
            if node.type == "parameter_declaration":
                declarator = node.child_by_field_name("declarator")
                record(
                    _cpp_variable_name(declarator),
                    node.child_by_field_name("type"),
                    declarator,
                )
            elif node.type == "declaration":
                type_node = node.child_by_field_name("type")
                for child in node.named_children:
                    if child == type_node:
                        continue
                    declarator = (
                        child.child_by_field_name("declarator")
                        if child.type == "init_declarator"
                        else child
                    )
                    record(_cpp_variable_name(declarator), type_node, declarator)

        class_node = function.parent
        while class_node is not None and class_node.type != "class_specifier":
            class_node = class_node.parent

        if class_node is None:
            declarator_text = _node_text(function.child_by_field_name("declarator"))
            qualified_name = declarator_text.split("(", 1)[0].strip()
            name_parts = qualified_name.split("::")
            if len(name_parts) > 1:
                class_name = name_parts[-2].strip()
                matches = [
                    node for node in _walk(root)
                    if node.type == "class_specifier"
                    and _node_text(node.child_by_field_name("name")) == class_name
                ]
                if len(matches) == 1:
                    class_node = matches[0]

        if class_node is not None:
            field_list = class_node.child_by_field_name("body")
            if field_list is not None:
                for field in field_list.named_children:
                    if field.type != "field_declaration":
                        continue
                    type_node = field.child_by_field_name("type")
                    for child in field.named_children:
                        if child == type_node:
                            continue
                        declarator = (
                            child.child_by_field_name("declarator")
                            if child.type == "init_declarator"
                            else child
                        )
                        record(_cpp_variable_name(declarator), type_node, declarator)

        return {
            name for name, is_numeric in variable_kinds.items()
            if is_numeric is True
        }

    @staticmethod
    def _simple_variable_name(node: Node | None) -> str:
        node = _unwrap_parentheses(node)
        if node is None:
            return ""
        if node.type == "identifier":
            return _node_text(node)
        if node.type == "field_expression":
            object_node = node.child_by_field_name("argument")
            field_node = node.child_by_field_name("field")
            operator = _node_text(node.child_by_field_name("operator"))
            if (
                object_node is not None
                and _node_text(object_node) == "this"
                and operator == "->"
                and field_node is not None
            ):
                return _node_text(field_node)
        return ""

    def _direct_assignments(self, branch: Node | None) -> list[Node]:
        if branch is None:
            return []
        if branch.type == "else_clause":
            named_children = branch.named_children
            if len(named_children) != 1:
                return []
            branch = named_children[0]
        statements = (
            branch.named_children
            if branch.type == "compound_statement"
            else [branch]
        )
        return [
            statement.named_children[0]
            for statement in statements
            if statement.type == "expression_statement"
            and len(statement.named_children) == 1
            and statement.named_children[0].type == "assignment_expression"
        ]

    def _check_guarded_difference_updates(self, root: Node) -> None:
        operators = {">", ">=", "<", "<="}
        for conditional in _walk(root):
            if conditional.type != "if_statement":
                continue
            condition_clause = conditional.child_by_field_name("condition")
            condition = _unwrap_parentheses(condition_clause)
            comparisons = self._guarded_comparisons(condition)
            if not comparisons:
                continue

            function = conditional.parent
            while function is not None and function.type != "function_definition":
                function = function.parent
            if function is None:
                continue
            numeric_variables = self._numeric_variables_in_function(function, root)
            branches = [
                (comparison, conditional.child_by_field_name("consequence"), True)
                for comparison in comparisons
            ]
            alternative = conditional.child_by_field_name("alternative")
            simple_operator = (
                _node_text(condition.child_by_field_name("operator"))
                if condition is not None and condition.type == "binary_expression"
                else ""
            )
            if alternative is not None and simple_operator in operators:
                branches.append((condition, alternative, False))

            for comparison, branch, condition_is_true in branches:
                operator = _node_text(comparison.child_by_field_name("operator"))
                left = self._simple_variable_name(
                    comparison.child_by_field_name("left")
                )
                right = self._simple_variable_name(
                    comparison.child_by_field_name("right")
                )
                if (
                    operator not in operators
                    or not left or not right or left == right
                    or left not in numeric_variables or right not in numeric_variables
                ):
                    continue
                if condition_is_true:
                    greater, lesser = (
                        (left, right) if operator in {">", ">="} else (right, left)
                    )
                else:
                    greater, lesser = (
                        (right, left) if operator in {">", ">="} else (left, right)
                    )

                for assignment in self._direct_assignments(branch):
                    if _node_text(assignment.child_by_field_name("operator")) != "=":
                        continue
                    target = self._simple_variable_name(
                        assignment.child_by_field_name("left")
                    )
                    value = _unwrap_parentheses(assignment.child_by_field_name("right"))
                    if value is None or value.type != "binary_expression":
                        continue
                    if _node_text(value.child_by_field_name("operator")) != "-":
                        continue
                    sub_left = self._simple_variable_name(value.child_by_field_name("left"))
                    sub_right = self._simple_variable_name(value.child_by_field_name("right"))
                    if (target, sub_left, sub_right) != (greater, lesser, greater):
                        continue

                    self._add_issue(
                        assignment,
                        title="State update reverses a guarded difference",
                        description=(
                            f"The branch condition establishes that '{greater}' is at least "
                            f"'{lesser}', but this update assigns '{lesser} - {greater}' to "
                            f"'{greater}'. The result can become negative or underflow."
                        ),
                        recommendation=(
                            "Verify the subtraction order; use the difference consistent with "
                            "the branch condition if this state is meant to remain non-negative."
                        ),
                        severity=Severity.warning,
                        category=Category.correctness,
                    )

    def _guarded_comparisons(self, condition: Node | None) -> list[Node]:
        condition = _unwrap_parentheses(condition)
        if condition is None or condition.type != "binary_expression":
            return []
        operator = _node_text(condition.child_by_field_name("operator"))
        if operator == "&&":
            return [
                *self._guarded_comparisons(condition.child_by_field_name("left")),
                *self._guarded_comparisons(condition.child_by_field_name("right")),
            ]
        return [condition] if operator in {">", ">=", "<", "<="} else []

    def _is_ancestor_or_self(self, ancestor: Node | None, target: Node) -> bool:
        if ancestor is None:
            return False
        curr: Node | None = target
        while curr is not None:
            if curr == ancestor:
                return True
            curr = curr.parent
        return False

    def _branch_always_terminates(self, node: Node | None) -> bool:
        if node is None:
            return False
        for child in _walk(node):
            if child.type in {"return_statement", "throw_statement", "break_statement", "continue_statement"}:
                return True
            if child.type == "call_expression":
                fn = _node_text(child.child_by_field_name("function"))
                if fn in {"exit", "abort", "std::exit", "std::abort", "quick_exit", "terminate"}:
                    return True
        return False

    def _is_null_guarded(self, node: Node, ptr_name: str) -> bool:
        curr = node.parent
        child_of_curr = node
        while curr is not None:
            if curr.type == "conditional_expression":
                cond = curr.child_by_field_name("condition") or (curr.children[0] if curr.children else None)
                consequence = curr.child_by_field_name("consequence")
                alternative = curr.child_by_field_name("alternative")
                cond_text = _node_text(cond).replace(" ", "")
                if re.search(r"\b" + re.escape(ptr_name) + r"\b", cond_text):
                    if re.search(r"!" + re.escape(ptr_name) + r"\b|" + re.escape(ptr_name) + r"==(nullptr|NULL|0)", cond_text):
                        if self._is_ancestor_or_self(alternative, node):
                            return True
                    else:
                        if self._is_ancestor_or_self(consequence, node):
                            return True

            if curr.type == "if_statement":
                cond = curr.child_by_field_name("condition")
                if cond is None:
                    for c in curr.children:
                        if c.type == "condition_clause":
                            cond = c
                            break
                cond_text = _node_text(cond).replace(" ", "")
                consequence = curr.child_by_field_name("consequence")
                alternative = curr.child_by_field_name("alternative")
                if re.search(r"\b" + re.escape(ptr_name) + r"\b", cond_text):
                    if re.search(r"!" + re.escape(ptr_name) + r"\b|" + re.escape(ptr_name) + r"==(nullptr|NULL|0)", cond_text):
                        if alternative and self._is_ancestor_or_self(alternative, node):
                            return True
                    else:
                        if consequence and self._is_ancestor_or_self(consequence, node):
                            return True

            if curr.type == "compound_statement":
                for sibling in curr.children:
                    if sibling == child_of_curr:
                        break
                    if sibling.type == "if_statement":
                        s_cond = sibling.child_by_field_name("condition")
                        if s_cond is None:
                            for c in sibling.children:
                                if c.type == "condition_clause":
                                    s_cond = c
                                    break
                        s_cond_text = _node_text(s_cond).replace(" ", "")
                        if re.search(r"\b" + re.escape(ptr_name) + r"\b", s_cond_text) and re.search(
                            r"!" + re.escape(ptr_name) + r"\b|" + re.escape(ptr_name) + r"==(nullptr|NULL|0)",
                            s_cond_text,
                        ):
                            s_consequence = sibling.child_by_field_name("consequence")
                            if self._branch_always_terminates(s_consequence):
                                return True

            child_of_curr = curr
            curr = curr.parent
        return False

    def _is_empty_guarded(self, node: Node, container_name: str) -> bool:
        curr = node.parent
        child_of_curr = node
        while curr is not None:
            if curr.type == "conditional_expression":
                cond = curr.child_by_field_name("condition") or (curr.children[0] if curr.children else None)
                consequence = curr.child_by_field_name("consequence")
                alternative = curr.child_by_field_name("alternative")
                cond_text = _node_text(cond).replace(" ", "")
                if re.search(r"\b" + re.escape(container_name) + r"\b", cond_text):
                    if f"{container_name}.empty()" in cond_text:
                        parts = cond_text.split(f"{container_name}.empty()")[0]
                        if parts.endswith("!"):
                            if self._is_ancestor_or_self(consequence, node):
                                return True
                        else:
                            if self._is_ancestor_or_self(alternative, node):
                                return True
                    if f"{container_name}.size()>0" in cond_text or f"{container_name}.size()!=0" in cond_text:
                        if self._is_ancestor_or_self(consequence, node):
                            return True

            if curr.type == "if_statement":
                cond = curr.child_by_field_name("condition")
                if cond is None:
                    for c in curr.children:
                        if c.type == "condition_clause":
                            cond = c
                            break
                cond_text = _node_text(cond).replace(" ", "")
                consequence = curr.child_by_field_name("consequence")
                alternative = curr.child_by_field_name("alternative")
                if re.search(r"\b" + re.escape(container_name) + r"\b", cond_text):
                    if (
                        f"!{container_name}.empty()" in cond_text
                        or f"{container_name}.size()>0" in cond_text
                        or f"{container_name}.size()!=0" in cond_text
                    ):
                        if consequence and self._is_ancestor_or_self(consequence, node):
                            return True
                    elif f"{container_name}.empty()" in cond_text:
                        if alternative and self._is_ancestor_or_self(alternative, node):
                            return True

            if curr.type == "compound_statement":
                for sibling in curr.children:
                    if sibling == child_of_curr:
                        break
                    if sibling.type == "if_statement":
                        s_cond = sibling.child_by_field_name("condition")
                        if s_cond is None:
                            for c in sibling.children:
                                if c.type == "condition_clause":
                                    s_cond = c
                                    break
                        s_cond_text = _node_text(s_cond).replace(" ", "")
                        if f"{container_name}.empty()" in s_cond_text or f"{container_name}.size()==0" in s_cond_text:
                            s_consequence = sibling.child_by_field_name("consequence")
                            if self._branch_always_terminates(s_consequence):
                                return True

            child_of_curr = curr
            curr = curr.parent
        return False

    # ─────────────────────────────────────────────────────────────────────────
    # Check 1: Assignments in Conditions
    # ─────────────────────────────────────────────────────────────────────────
    def _check_assignments_in_conditions(self, root: Node) -> None:
        for node in _walk(root):
            if node.type in {"if_statement", "while_statement", "do_statement"}:
                cond = node.child_by_field_name("condition")
                if cond is None:
                    for child in node.children:
                        if child.type == "condition_clause":
                            cond = child
                            break
                if cond is None:
                    continue

                inner = _unwrap_parentheses(cond)
                if inner is not None and inner.type == "assignment_expression":
                    op = inner.child_by_field_name("operator")
                    op_text = _node_text(op) if op else "="
                    if op_text == "=":
                        left = _node_text(inner.child_by_field_name("left"))
                        right = _node_text(inner.child_by_field_name("right"))
                        self._add_issue(
                            inner,
                            title="Assignment in condition expression",
                            description=(
                                f"The conditional expression uses assignment ('{left} = {right}') "
                                "instead of equality comparison ('=='). This assigns the value rather "
                                "than testing for equality."
                            ),
                            recommendation=f"Replace '=' with '==' to compare '{left}' with '{right}', or add explicit parentheses if assignment was intended.",
                            severity=Severity.error,
                            category=Category.correctness,
                        )

    # ─────────────────────────────────────────────────────────────────────────
    # Check 2: Negative Subscripts Anywhere
    # ─────────────────────────────────────────────────────────────────────────
    def _check_negative_subscripts(self, root: Node) -> None:
        for node in _walk(root):
            if node.type == "subscript_expression":
                arg_list = node.child_by_field_name("index")
                if arg_list is None:
                    for child in node.children:
                        if child.type in {"subscript_argument_list", "number_literal", "unary_expression"}:
                            arg_list = child
                            break
                if arg_list:
                    arg_text = _node_text(arg_list).strip("[] ")
                    if re.fullmatch(r"-\d+", arg_text):
                        arr_ident = node.child_by_field_name("argument") or (
                            node.children[0] if node.children else None
                        )
                        arr_name = _node_text(arr_ident)
                        self._add_issue(
                            node,
                            title="Array index out of bounds (negative index)",
                            description=(
                                f"Negative index '{arg_text}' used on '{arr_name}'. "
                                "In C++, negative array indexing is invalid and leads to undefined behavior."
                            ),
                            recommendation="Ensure array indices are non-negative and within valid bounds.",
                            severity=Severity.error,
                            category=Category.correctness,
                        )

    # ─────────────────────────────────────────────────────────────────────────
    # Per-Function Analysis
    # ─────────────────────────────────────────────────────────────────────────
    def _check_functions(self, root: Node) -> None:
        for node in _walk(root):
            if node.type == "function_definition":
                self._analyze_function(node)

    def _analyze_function(self, func: Node) -> None:
        ret_type_node = func.child_by_field_name("type")
        ret_type = _node_text(ret_type_node).strip()
        decl = func.child_by_field_name("declarator")
        func_name = ""
        is_pointer_ret = False
        is_reference_ret = False

        if decl:
            if decl.type == "pointer_declarator":
                is_pointer_ret = True
            elif decl.type == "reference_declarator":
                is_reference_ret = True
            for child in _walk(decl):
                if child.type == "identifier":
                    func_name = _node_text(child)
                    break

        body = func.child_by_field_name("body")
        if body is None or body.type != "compound_statement":
            return

        if (
            ret_type
            and ret_type != "void"
            and func_name != "main"
            and not func_name.startswith("~")
        ):
            self._check_missing_returns(func, func_name, ret_type, body)

        self._analyze_function_body(body, func, is_pointer_ret, is_reference_ret)

    # ─────────────────────────────────────────────────────────────────────────
    # Check 6: Missing Return Path Analysis
    # ─────────────────────────────────────────────────────────────────────────
    def _check_missing_returns(
        self,
        func: Node,
        func_name: str,
        ret_type: str,
        body: Node,
    ) -> None:
        all_returns = [
            n for n in _walk(body)
            if n.type == "return_statement" and not self._is_in_nested_function(n, body)
        ]
        if not all_returns:
            self._add_issue(
                func,
                title="Missing return statement in non-void function",
                description=(
                    f"Function '{func_name}' declares return type '{ret_type}', "
                    "but has no return statement. Execution falling off the end of a non-void "
                    "function causes undefined behavior in C++."
                ),
                recommendation=f"Add a return statement returning a value of type '{ret_type}'.",
                severity=Severity.error,
                category=Category.correctness,
            )
            return

        stmts = [c for c in body.children if c.is_named and c.type not in {"{", "}"}]
        if stmts:
            last_stmt = stmts[-1]
            if last_stmt.type == "if_statement":
                has_else = False
                for child in last_stmt.children:
                    if child.type in {"else_clause", "compound_statement"} and child != last_stmt.child_by_field_name("consequence"):
                        has_else = True
                if not has_else:
                    self._add_issue(
                        last_stmt,
                        title="Missing return path in non-void function",
                        description=(
                            f"Function '{func_name}' does not return a value if the condition "
                            "in the final 'if' statement evaluates to false. Falling off the end "
                            "causes undefined behavior."
                        ),
                        recommendation=f"Add a return statement after the 'if' block or provide an 'else' return.",
                        severity=Severity.error,
                        category=Category.correctness,
                    )

    def _is_in_nested_function(self, node: Node, outer_body: Node) -> bool:
        curr = node.parent
        while curr is not None and curr != outer_body:
            if curr.type in {"lambda_expression", "function_definition"}:
                return True
            curr = curr.parent
        return False

    # ─────────────────────────────────────────────────────────────────────────
    # Function Body Sequential Checks
    # ─────────────────────────────────────────────────────────────────────────
    def _analyze_function_body(
        self,
        body: Node,
        func: Node,
        is_pointer_ret: bool,
        is_reference_ret: bool,
    ) -> None:
        fixed_arrays: dict[str, int] = {}
        empty_containers: dict[str, str] = {}
        standard_containers: dict[str, str] = {}
        numeric_constants: dict[str, int] = {}
        pointer_state: dict[str, str] = {}
        primitive_initialized: dict[str, bool] = {}
        local_vars: set[str] = set()

        params = func.child_by_field_name("declarator")
        param_names: set[str] = set()
        if params:
            for child in _walk(params):
                if child.type == "parameter_declaration":
                    pident = child.child_by_field_name("declarator")
                    if pident:
                        for c in _walk(pident):
                            if c.type == "identifier":
                                param_names.add(_node_text(c))
                    container_type = _standard_container_type(
                        child.child_by_field_name("type")
                    )
                    container_name = _declared_name(pident)
                    if container_type and container_name:
                        standard_containers[container_name] = container_type

        for stmt in body.children:
            if not stmt.is_named:
                continue

            if stmt.type == "declaration":
                self._process_declaration(
                    stmt,
                    fixed_arrays,
                    empty_containers,
                    standard_containers,
                    numeric_constants,
                    pointer_state,
                    primitive_initialized,
                    local_vars,
                )

            if stmt.type == "for_statement":
                self._check_for_loop(
                    stmt,
                    fixed_arrays,
                    empty_containers,
                    standard_containers,
                    numeric_constants,
                )

            self._check_statement_expressions(
                stmt,
                fixed_arrays,
                empty_containers,
                standard_containers,
                numeric_constants,
                pointer_state,
                primitive_initialized,
                local_vars,
                param_names,
                is_pointer_ret,
                is_reference_ret,
            )

    def _process_declaration(
        self,
        stmt: Node,
        fixed_arrays: dict[str, int],
        empty_containers: dict[str, str],
        standard_containers: dict[str, str],
        numeric_constants: dict[str, int],
        pointer_state: dict[str, str],
        primitive_initialized: dict[str, bool],
        local_vars: set[str],
    ) -> None:
        standard_container = _standard_container_type(
            stmt.child_by_field_name("type")
        )
        if standard_container:
            for child in stmt.children:
                declarator = (
                    child.child_by_field_name("declarator")
                    if child.type == "init_declarator"
                    else child
                )
                name = _declared_name(declarator)
                if name:
                    standard_containers[name] = standard_container

        found_fixed_array = False
        for child in stmt.children:
            declarator = (
                child.child_by_field_name("declarator")
                if child.type == "init_declarator"
                else child
            )
            arr_info = _extract_array_size(declarator)
            if arr_info:
                name, size = arr_info
                if size is None and child.type == "init_declarator":
                    initializer = child.child_by_field_name("value")
                    if (
                        initializer
                        and initializer.type == "initializer_list"
                        and not initializer.has_error
                    ):
                        elements = initializer.named_children
                        if all(element.type != "ERROR" for element in elements):
                            size = len(elements)
                local_vars.add(name)
                if size is not None:
                    fixed_arrays[name] = size
                found_fixed_array = True
        if found_fixed_array:
            return

        std_arr_info = _extract_std_array_info(stmt)
        if std_arr_info:
            name, size = std_arr_info
            local_vars.add(name)
            if size is not None:
                fixed_arrays[name] = size
            return

        container_info = _extract_container_declaration(stmt)
        if container_info:
            name, ctype, is_empty = container_info
            local_vars.add(name)
            if is_empty:
                empty_containers[name] = ctype
            return

        type_node = stmt.child_by_field_name("type")
        type_text = _node_text(type_node)
        is_pointer_type = "*" in type_text
        is_primitive = _is_primitive_or_pointer(type_node)
        is_static = any(c.type == "storage_class_specifier" and _node_text(c) == "static" for c in stmt.children)

        for child in stmt.children:
            if child.type == "init_declarator":
                decl = child.child_by_field_name("declarator")
                decl_name = _node_text(decl).lstrip("*& ")
                local_vars.add(decl_name)
                val = child.child_by_field_name("value")
                if decl and decl.type == "identifier" and _is_integer_type(type_node):
                    numeric_value = _parse_integer_literal(val)
                    if numeric_value is not None:
                        numeric_constants[decl_name] = numeric_value
                if is_pointer_type or (decl and decl.type == "pointer_declarator"):
                    if _is_null_node(val):
                        pointer_state[decl_name] = "NULL"
                    else:
                        pointer_state[decl_name] = "NON_NULL"
                primitive_initialized[decl_name] = True

            elif child.type == "identifier":
                ident_name = _node_text(child)
                local_vars.add(ident_name)
                if is_primitive and not is_static:
                    primitive_initialized[ident_name] = False
                if is_pointer_type and not is_static:
                    pointer_state[ident_name] = "UNINITIALIZED"

    def _check_for_loop(
        self,
        for_stmt: Node,
        fixed_arrays: dict[str, int],
        empty_containers: dict[str, str],
        standard_containers: dict[str, str],
        numeric_constants: dict[str, int],
    ) -> None:
        cond = for_stmt.child_by_field_name("condition")
        if cond is None:
            for child in for_stmt.children:
                if child.type == "binary_expression":
                    cond = child
                    break
        if cond is None or cond.type != "binary_expression":
            return

        op = cond.child_by_field_name("operator")
        op_text = _node_text(op) if op else ""
        if op_text not in {"<=", ">="}:
            return

        left = cond.child_by_field_name("left")
        right = cond.child_by_field_name("right")
        left_text = _node_text(left)
        right_text = _node_text(right)

        container_name = None
        size_bound = None
        if right and right.type == "call_expression":
            fn = right.child_by_field_name("function")
            if fn and fn.type == "field_expression":
                field_op = fn.child_by_field_name("field")
                obj = fn.child_by_field_name("argument")
                obj_name = _node_text(obj)
                if (
                    field_op
                    and _node_text(field_op) in {"size", "length"}
                    and obj_name in standard_containers
                ):
                    container_name = obj_name
                    size_bound = f"{container_name}.{_node_text(field_op)}()"

        body = for_stmt.child_by_field_name("body")
        if body is None:
            return

        loop_var = left_text
        if container_name and self._is_simple_zero_starting_loop(for_stmt, loop_var):
            for sub in _walk(body):
                if sub.type == "subscript_expression":
                    obj_name = _node_text(
                        sub.child_by_field_name("argument")
                        or (sub.children[0] if sub.children else None)
                    )
                    idx_node = sub.child_by_field_name("index") or (
                        sub.children[-1] if len(sub.children) > 1 else None
                    )
                    idx_text = _node_text(idx_node).strip("[] ")
                    if obj_name == container_name and idx_text == loop_var:
                        self._add_loop_bounds_issue(cond, loop_var, container_name, size_bound)
                        break

        if op_text != "<=" or not self._is_simple_zero_starting_loop(for_stmt, loop_var):
            return

        bound = _parse_integer_literal(right)
        if bound is None and right and right.type == "identifier":
            bound = numeric_constants.get(right_text)
        if bound is None or self._loop_body_modifies(body, right_text if right and right.type == "identifier" else ""):
            return

        for sub in _walk(body):
            if sub.type != "subscript_expression":
                continue
            obj_name = _node_text(
                sub.child_by_field_name("argument")
                or (sub.children[0] if sub.children else None)
            )
            idx_node = sub.child_by_field_name("index") or (
                sub.children[-1] if len(sub.children) > 1 else None
            )
            idx_text = _node_text(idx_node).strip("[] ")
            if (
                obj_name in fixed_arrays
                and idx_text == loop_var
                and bound >= fixed_arrays[obj_name]
            ):
                self._add_loop_bounds_issue(cond, loop_var, obj_name, right_text)
                break

    def _is_simple_zero_starting_loop(self, for_stmt: Node, loop_var: str) -> bool:
        initializer = None
        update = None
        for child in for_stmt.named_children:
            if child.type in {"declaration", "assignment_expression"} and initializer is None:
                initializer = child
            elif child.type == "update_expression":
                update = child

        initial_value = None
        if initializer and initializer.type == "declaration":
            for child in initializer.children:
                if child.type == "init_declarator":
                    declarator = child.child_by_field_name("declarator")
                    value = child.child_by_field_name("value")
                    if _node_text(declarator) == loop_var:
                        initial_value = _parse_integer_literal(value)
                        break
        elif initializer:
            left = initializer.child_by_field_name("left")
            right = initializer.child_by_field_name("right")
            if _node_text(left) == loop_var:
                initial_value = _parse_integer_literal(right)

        update_text = _node_text(update).replace(" ", "") if update else ""
        return initial_value == 0 and update_text in {
            f"++{loop_var}",
            f"{loop_var}++",
        }

    def _loop_body_modifies(self, body: Node, variable: str) -> bool:
        if not variable:
            return False
        for node in _walk(body):
            if node.type == "assignment_expression":
                if _node_text(node.child_by_field_name("left")) == variable:
                    return True
            elif node.type == "update_expression":
                if re.search(r"\b" + re.escape(variable) + r"\b", _node_text(node)):
                    return True
        return False

    def _add_loop_bounds_issue(
        self,
        condition: Node,
        loop_var: str,
        array_name: str,
        size_bound: str,
    ) -> None:
        self._add_issue(
            condition,
            title="Off-by-one error in loop condition",
            description=(
                f"Loop condition '{_node_text(condition)}' allows '{loop_var}' to reach "
                f"{size_bound}. Accessing '{array_name}[{loop_var}]' on the final iteration "
                "will read past the end of the array or container."
            ),
            recommendation=(
                f"Use a strict upper bound, for example '{loop_var} < {size_bound}', "
                "and ensure the bound is within the valid index range."
            ),
            severity=Severity.error,
            category=Category.correctness,
        )

    def _check_statement_expressions(
        self,
        stmt: Node,
        fixed_arrays: dict[str, int],
        empty_containers: dict[str, str],
        standard_containers: dict[str, str],
        numeric_constants: dict[str, int],
        pointer_state: dict[str, str],
        primitive_initialized: dict[str, bool],
        local_vars: set[str],
        param_names: set[str],
        is_pointer_ret: bool,
        is_reference_ret: bool,
    ) -> None:
        for node in _walk(stmt):
            # A. Out of bounds subscript check on fixed_arrays
            if node.type == "subscript_expression":
                arr_ident = node.child_by_field_name("argument") or (node.children[0] if node.children else None)
                arr_name = _node_text(arr_ident)
                idx_node = node.child_by_field_name("index") or (node.children[-1] if len(node.children) > 1 else None)
                idx_text = _node_text(idx_node).strip("[] ")
                if arr_name in fixed_arrays and re.fullmatch(r"\d+", idx_text):
                    idx_val = int(idx_text)
                    max_size = fixed_arrays[arr_name]
                    if idx_val >= max_size:
                        self._add_issue(
                            node,
                            title="Array index out of bounds",
                            description=(
                                f"Index {idx_val} is out of bounds for array '{arr_name}' of declared size {max_size} "
                                f"(valid indices are 0 to {max_size - 1})."
                            ),
                            recommendation=f"Use an index within the range [0, {max_size - 1}].",
                            severity=Severity.error,
                            category=Category.correctness,
                        )

                if arr_name in empty_containers and not self._is_empty_guarded(node, arr_name):
                    self._add_issue(
                        node,
                        title="Accessing element of empty container",
                        description=(
                            f"Accessing element on container '{arr_name}' which was default-constructed "
                            "and has no elements causes undefined behavior."
                        ),
                        recommendation=f"Add elements to '{arr_name}' or check '!{arr_name}.empty()' before accessing.",
                        severity=Severity.error,
                        category=Category.correctness,
                    )

            # B. Empty container method access: v.front(), v.back(), etc.
            if node.type == "call_expression":
                fn = node.child_by_field_name("function")
                if fn and fn.type == "field_expression":
                    obj = fn.child_by_field_name("argument")
                    field_name = fn.child_by_field_name("field")
                    obj_name = _node_text(obj)
                    m_name = _node_text(field_name)
                    if obj_name in empty_containers:
                        if m_name in _ACCESS_EMPTY_METHODS and not self._is_empty_guarded(node, obj_name):
                            self._add_issue(
                                node,
                                title="Accessing element of empty container",
                                description=(
                                    f"Calling '{m_name}()' on container '{obj_name}' which is empty "
                                    "causes undefined behavior in C++."
                                ),
                                recommendation=f"Verify that '!{obj_name}.empty()' before calling '{m_name}()'.",
                                severity=Severity.error,
                                category=Category.correctness,
                            )
                        elif m_name in _MODIFYING_CONTAINER_METHODS:
                            empty_containers.pop(obj_name, None)

            # C. Container division without empty check: total / v.size()
            if node.type == "binary_expression":
                op = node.child_by_field_name("operator")
                op_text = _node_text(op) if op else ""
                if op_text in {"/", "%"}:
                    right = node.child_by_field_name("right")
                    if right and right.type == "call_expression":
                        fn = right.child_by_field_name("function")
                        if fn and fn.type == "field_expression":
                            f_obj = fn.child_by_field_name("argument")
                            f_field = fn.child_by_field_name("field")
                            c_name = _node_text(f_obj)
                            if (
                                f_field
                                and _node_text(f_field) in {"size", "length"}
                                and c_name in standard_containers
                            ):
                                if not self._is_empty_guarded(node, c_name):
                                    self._add_issue(
                                        node,
                                        title="Potential division by empty container size",
                                        description=(
                                            f"Division by '{c_name}.{_node_text(f_field)}()' may result in division "
                                            f"by zero if '{c_name}' is empty."
                                        ),
                                        recommendation=f"Check that '!{c_name}.empty()' before dividing, or provide a fallback value.",
                                        severity=Severity.warning,
                                        category=Category.correctness,
                                    )

            # D. Null pointer dereference
            # *p
            if node.type == "pointer_expression":
                op = node.children[0] if node.children else None
                if op and _node_text(op) == "*":
                    arg = node.child_by_field_name("argument") or (node.children[-1] if len(node.children) > 1 else None)
                    arg_name = _node_text(arg)
                    if pointer_state.get(arg_name) == "NULL" and not self._is_null_guarded(node, arg_name):
                        self._add_issue(
                            node,
                            title="Null pointer dereference",
                            description=(
                                f"Pointer '{arg_name}' is dereferenced but is known to be null (nullptr/NULL/0)."
                            ),
                            recommendation=f"Verify that '{arg_name}' is not null before dereferencing it.",
                            severity=Severity.critical,
                            category=Category.correctness,
                        )
                    elif pointer_state.get(arg_name) == "UNINITIALIZED" and not self._is_null_guarded(node, arg_name):
                        self._add_issue(
                            node,
                            title="Dereference of uninitialized pointer",
                            description=(
                                f"Pointer '{arg_name}' is dereferenced before being initialized."
                            ),
                            recommendation=f"Initialize '{arg_name}' with a valid address before dereferencing.",
                            severity=Severity.critical,
                            category=Category.correctness,
                        )

            # p->field
            if node.type == "field_expression":
                op = node.child_by_field_name("operator")
                if op is None:
                    for child in node.children:
                        if _node_text(child) == "->":
                            op = child
                            break
                if op and _node_text(op) == "->":
                    obj = node.child_by_field_name("argument") or (node.children[0] if node.children else None)
                    obj_name = _node_text(obj)
                    if pointer_state.get(obj_name) == "NULL" and not self._is_null_guarded(node, obj_name):
                        self._add_issue(
                            node,
                            title="Null pointer dereference",
                            description=(
                                f"Member access '->' on pointer '{obj_name}' which is known to be null."
                            ),
                            recommendation=f"Check '{obj_name} != nullptr' before accessing members.",
                            severity=Severity.critical,
                            category=Category.correctness,
                        )
                    elif pointer_state.get(obj_name) == "UNINITIALIZED" and not self._is_null_guarded(node, obj_name):
                        self._add_issue(
                            node,
                            title="Member access on uninitialized pointer",
                            description=(
                                f"Member access '->' on pointer '{obj_name}' which is uninitialized."
                            ),
                            recommendation=f"Initialize '{obj_name}' with a valid object address.",
                            severity=Severity.critical,
                            category=Category.correctness,
                        )

            # Update pointer / variable state on assignment
            if node.type == "assignment_expression":
                left = node.child_by_field_name("left")
                right = node.child_by_field_name("right")
                left_name = _node_text(left)
                if left_name in pointer_state:
                    if _is_null_node(right):
                        pointer_state[left_name] = "NULL"
                    else:
                        pointer_state[left_name] = "NON_NULL"
                if left_name in primitive_initialized:
                    primitive_initialized[left_name] = True
                if left_name in numeric_constants:
                    numeric_value = _parse_integer_literal(right)
                    if numeric_value is None:
                        numeric_constants.pop(left_name, None)
                    else:
                        numeric_constants[left_name] = numeric_value
                if left_name in empty_containers:
                    empty_containers.pop(left_name, None)

            # E. Uninitialized primitive variable usage
            if node.type == "identifier":
                name = _node_text(node)
                if primitive_initialized.get(name) is False:
                    if not self._is_assignment_target(node):
                        self._add_issue(
                            node,
                            title="Use of uninitialized variable",
                            description=(
                                f"Local variable '{name}' is read before being initialized. "
                                "In C++, uninitialized local primitive variables have indeterminate garbage values."
                            ),
                            recommendation=f"Initialize '{name}' at declaration (e.g. '{name} = 0;') before use.",
                            severity=Severity.error,
                            category=Category.correctness,
                        )
                        primitive_initialized[name] = True

            # F. Returning reference or pointer to local variable
            if node.type == "return_statement":
                val = node.child_by_field_name("value")
                if val is None:
                    named = [c for c in node.children if c.is_named and c.type != "return"]
                    if named:
                        val = named[0]

                if val:
                    # return &local;
                    if val.type == "pointer_expression":
                        op = val.children[0] if val.children else None
                        if op and _node_text(op) == "&":
                            arg = val.child_by_field_name("argument") or (val.children[-1] if len(val.children) > 1 else None)
                            ret_target = _node_text(arg)
                            if ret_target in local_vars and ret_target not in param_names:
                                self._add_issue(
                                    node,
                                    title="Returning address of local variable",
                                    description=(
                                        f"Returning address of local variable '{ret_target}'. "
                                        "The local variable is destroyed when the function returns, "
                                        "leaving a dangling pointer."
                                    ),
                                    recommendation="Return by value or allocate memory on the heap instead of returning the address of a local variable.",
                                    severity=Severity.critical,
                                    category=Category.correctness,
                                )

                    # function returning reference: return local;
                    if is_reference_ret and val.type == "identifier":
                        ret_target = _node_text(val)
                        if ret_target in local_vars and ret_target not in param_names:
                            self._add_issue(
                                node,
                                title="Returning reference to local variable",
                                description=(
                                    f"Returning reference to local variable '{ret_target}'. "
                                    "The local variable is destroyed upon return, leaving a dangling reference."
                                ),
                                recommendation="Return by value or return a reference to an object with lifetime exceeding the function call.",
                                severity=Severity.critical,
                                category=Category.correctness,
                            )

    def _is_assignment_target(self, node: Node) -> bool:
        parent = node.parent
        if parent is None:
            return False
        if parent.type == "assignment_expression" and parent.child_by_field_name("left") == node:
            return True
        if parent.type in {"init_declarator", "declaration"}:
            return True
        if parent.type == "pointer_expression":
            op = parent.children[0] if parent.children else None
            if op and _node_text(op) == "&":
                return True
        if parent.type == "binary_expression":
            op = parent.child_by_field_name("operator")
            if op and _node_text(op) == ">>":
                return True
        return False


def analyze_cpp(code: str) -> list[Issue]:
    """Run parser-backed semantic and correctness checks on C++ source code."""
    tree = _parse_source("cpp", code)
    if tree is None or tree.root_node.has_error:
        return []

    visitor = _CppVisitor(code)
    issues = visitor.analyze(tree.root_node)
    return issues
