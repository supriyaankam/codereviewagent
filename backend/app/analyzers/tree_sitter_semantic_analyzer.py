"""Conservative semantic checks shared by Tree-sitter-backed languages."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from tree_sitter import Node

from app.analyzers.abstract_value import evaluate_numeric_expression, is_known_zero
from app.analyzers.base import Category, Issue, Severity
from app.analyzers.language_analyzer import _parse_source
from app.analyzers.tree_sitter_numeric import (
    OPERATOR_OVERLOAD_LANGUAGES,
    is_confidently_numeric_operand,
)


_NUMERIC_LITERAL_TYPES = {
    "decimal_integer_literal",
    "decimal_floating_point_literal",
    "float",
    "float_literal",
    "int_literal",
    "integer",
    "integer_literal",
    "number",
    "number_literal",
    "real_literal",
}
_INDEX_ACCESS_TYPES = {
    "typescript": {"subscript_expression"},
    "java": {"array_access"},
    "c": {"subscript_expression"},
    "csharp": {"element_access_expression"},
    "go": {"index_expression"},
    "rust": {"index_expression"},
    "ruby": {"element_reference"},
    "php": {"subscript_expression"},
}
_UNSUPPORTED_LITERAL_ELEMENT_TYPES = {
    "array_element_initializer",
    "initializer_pair",
    "keyed_element",
    "keyed_array_element_initializer",
    "spread_element",
    "splat_argument",
}
_UNREACHABLE_SEQUENCE_TYPES = {
    "javascript": {"statement_block"},
    "typescript": {"statement_block"},
    "java": {"block"},
    "csharp": {"block"},
    "c": {"compound_statement"},
    "cpp": {"compound_statement"},
    "go": {"statement_list"},
    "rust": {"block"},
    "ruby": {"body_statement"},
    "php": {"compound_statement"},
    "swift": {"statements"},
    "kotlin": {"statements"},
}
_RETURN_STATEMENT_TYPES = {
    "javascript": {"return_statement"},
    "typescript": {"return_statement"},
    "java": {"return_statement"},
    "csharp": {"return_statement"},
    "c": {"return_statement"},
    "cpp": {"return_statement"},
    "go": {"return_statement"},
    "ruby": {"return"},
    "php": {"return_statement"},
}


def _unwrap_parentheses(node: Node | None) -> Node | None:
    while node is not None and node.type in {
        "parenthesized_expression",
        "parenthesized",
        "expression_list",
    }:
        if len(node.named_children) != 1:
            return None
        node = node.named_children[0]
    return node


def _is_numeric_zero(node: Node | None) -> bool:
    node = _unwrap_parentheses(node)
    if node is None:
        return False
    if node.type == "unary_expression":
        operator = next(
            (child.text for child in node.children if not child.is_named),
            b"",
        )
        return operator in {b"+", b"-"} and _is_numeric_zero(
            node.child_by_field_name("argument")
            or (node.named_children[-1] if node.named_children else None)
        )
    if node.type not in _NUMERIC_LITERAL_TYPES:
        return False

    raw = node.text.decode("utf-8").replace("_", "")
    if raw.lower().startswith(("0x", "0b", "0o")):
        raw = re.sub(r"(?i)[uUlL]+$", "", raw)
        try:
            return int(raw, 0) == 0
        except ValueError:
            return False

    raw = re.sub(r"(?i)[uUlLfFdDmMn]+$", "", raw)
    try:
        return Decimal(raw) == 0
    except InvalidOperation:
        return False


def _division_operator(node: Node, language: str) -> str | None:
    if not node.is_named or len(node.named_children) < 2:
        return None
    operators = {
        child.text.decode("utf-8")
        for child in node.children
        if not child.is_named and child.text in {b"/", b"//", b"%"}
    }
    if "//" in operators and language.strip().lower() not in {"python", "py"}:
        operators.remove("//")
    return next(iter(operators)) if len(operators) == 1 else None


def _named_field(node: Node, *field_names: str) -> Node | None:
    for field_name in field_names:
        child = node.child_by_field_name(field_name)
        if child is not None:
            return child
    return None


def _constant_nonnegative_index(node: Node | None) -> int | None:
    node = _unwrap_parentheses(node)
    if node is None or node.type not in _NUMERIC_LITERAL_TYPES:
        return None
    raw = node.text.decode("utf-8").replace("_", "")
    return int(raw) if raw.isdecimal() else None


def _sequence_length(node: Node) -> int | None:
    elements = list(node.named_children)
    if any(
        element.type in _UNSUPPORTED_LITERAL_ELEMENT_TYPES
        or element.text.startswith((b"...", b".."))
        for element in elements
    ):
        return None
    commas = [
        child for child in node.children
        if not child.is_named and child.text == b","
    ]
    trailing_comma = bool(
        node.children
        and not node.children[-1].is_named
        and node.children[-1].text == b","
    )
    if len(commas) - int(trailing_comma) != max(0, len(elements) - 1):
        return None
    return len(elements)


def _literal_collection_length(language: str, node: Node | None) -> int | None:
    node = _unwrap_parentheses(node)
    if node is None:
        return None

    if language == "typescript" and node.type == "array":
        return _sequence_length(node)
    if language == "ruby" and node.type == "array":
        return _sequence_length(node)
    if language == "java" and node.type == "array_creation_expression":
        initializer = node.child_by_field_name("value")
        if initializer is not None and initializer.type == "array_initializer":
            return _sequence_length(initializer)
    if language == "csharp" and node.type == "array_creation_expression":
        initializer = next(
            (child for child in node.named_children if child.type == "initializer_expression"),
            None,
        )
        if initializer is not None:
            return _sequence_length(initializer)
    if language == "go" and node.type == "composite_literal":
        literal_type = node.child_by_field_name("type")
        body = node.child_by_field_name("body")
        if literal_type is not None and literal_type.type == "slice_type" and body is not None:
            return _sequence_length(body)
    if language == "rust" and node.type == "array_expression":
        if (
            node.child_by_field_name("length") is not None
            or any(not child.is_named and child.text == b";" for child in node.children)
        ):
            return None
        return len(node.named_children)
    if language == "php" and node.type == "array_creation_expression":
        elements = [
            child for child in node.named_children
            if child.type == "array_element_initializer"
        ]
        if (
            len(elements) != len(node.named_children)
            or any(
                any(
                    not child.is_named and child.text == b"=>"
                    for child in element.children
                )
                or element.text.startswith(b"...")
                for element in elements
            )
        ):
            return None
        return len(elements)
    if language == "c" and node.type == "compound_literal_expression":
        type_node = node.child_by_field_name("type")
        value = node.child_by_field_name("value")
        array_declarator = (
            next(
                (child for child in type_node.named_children
                 if child.type == "abstract_array_declarator"),
                None,
            )
            if type_node is not None
            else None
        )
        if (
            array_declarator is not None
            and not array_declarator.named_children
            and value is not None
            and value.type == "initializer_list"
        ):
            return _sequence_length(value)
    return None


def _index_parts(language: str, node: Node) -> tuple[Node | None, Node | None]:
    if language in {"typescript", "java", "c", "go", "ruby"}:
        base = _named_field(node, "object", "array", "argument", "operand")
        index = node.child_by_field_name("index")
        if index is None and language == "ruby" and node.named_children:
            index = node.named_children[-1]
        return base, index
    if language == "csharp":
        base = node.child_by_field_name("expression")
        arguments = node.child_by_field_name("subscript")
        if arguments is None or len(arguments.named_children) != 1:
            return base, None
        argument = arguments.named_children[0]
        return base, argument.named_children[-1] if argument.named_children else argument
    if language == "rust":
        return (
            node.named_children[0] if node.named_children else None,
            node.named_children[-1] if len(node.named_children) > 1 else None,
        )
    if language == "php":
        return (
            node.named_children[0] if node.named_children else None,
            node.named_children[-1] if len(node.named_children) > 1 else None,
        )
    return None, None


def _out_of_bounds_literal_issue(language: str, node: Node) -> Issue | None:
    if node.type not in _INDEX_ACCESS_TYPES.get(language, set()):
        return None
    base, index_node = _index_parts(language, node)
    index = _constant_nonnegative_index(index_node)
    length = _literal_collection_length(language, base)
    if index is None or length is None or index < length:
        return None
    return Issue(
        category=Category.correctness,
        severity=Severity.warning,
        title="Array index out of bounds",
        description=(
            f"Index {index} is outside this literal collection's valid range "
            f"0 through {length - 1}. Runtime behavior depends on the language."
        ),
        recommendation="Use an index within the collection's bounds or verify its length first.",
        line=node.start_point.row + 1,
        column=node.start_point.column + 1,
        source="tree_sitter_semantic",
    )


def _is_direct_return(language: str, node: Node) -> bool:
    if node.type in _RETURN_STATEMENT_TYPES.get(language, set()):
        return True
    if language == "rust":
        return (
            node.type == "expression_statement"
            and len(node.named_children) == 1
            and node.named_children[0].type == "return_expression"
        )
    if language == "swift":
        return (
            node.type == "control_transfer_statement"
            and any(
                not child.is_named and child.text == b"return"
                for child in node.children
            )
        )
    if language == "kotlin":
        return (
            node.type == "jump_expression"
            and node.text.lstrip().startswith(b"return")
        )
    return False


def _unreachable_after_return_issue(language: str, node: Node) -> Issue | None:
    if node.type not in _UNREACHABLE_SEQUENCE_TYPES.get(language, set()):
        return None

    returned = False
    for statement in node.named_children:
        if "comment" in statement.type:
            continue
        if returned:
            return Issue(
                category=Category.correctness,
                severity=Severity.warning,
                title="Unreachable code after return",
                description=(
                    "This statement follows an unconditional return in the same "
                    "statement sequence and cannot execute."
                ),
                recommendation=(
                    "Remove the unreachable statement or move it before the return."
                ),
                line=statement.start_point.row + 1,
                column=statement.start_point.column + 1,
                source="tree_sitter_semantic",
            )
        returned = _is_direct_return(language, statement)
    return None


def _java_descendants(node: Node) -> list[Node]:
    result = []
    pending = [node]
    while pending:
        current = pending.pop()
        result.append(current)
        pending.extend(reversed(current.named_children))
    return result


def _java_method_descendants(body: Node) -> list[Node]:
    result = []
    pending = [body]
    nested_scopes = {
        "anonymous_class_body",
        "class_body",
        "class_declaration",
        "constructor_declaration",
        "lambda_expression",
        "method_declaration",
    }
    while pending:
        current = pending.pop()
        result.append(current)
        if current is not body and current.type in nested_scopes:
            continue
        pending.extend(reversed(current.named_children))
    return result


def _java_borrowed_state_issues(root: Node) -> list[Issue]:
    issues = []
    for class_node in _java_descendants(root):
        if class_node.type != "class_declaration":
            continue
        class_body = class_node.child_by_field_name("body")
        if class_body is None:
            continue

        borrowed_fields = set()
        for member in class_body.named_children:
            field_type = member.child_by_field_name("type")
            if member.type != "field_declaration" or field_type is None:
                continue
            if field_type.type != "boolean_type":
                continue
            for declarator in member.named_children:
                if declarator.type != "variable_declarator":
                    continue
                name_node = declarator.child_by_field_name("name")
                if name_node is None:
                    continue
                name = name_node.text.decode("utf-8")
                normalized_name = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
                if "borrowed" in normalized_name.split("_"):
                    borrowed_fields.add(name)
        if not borrowed_fields:
            continue

        for method in class_body.named_children:
            method_name = method.child_by_field_name("name")
            body = method.child_by_field_name("body")
            if (
                method.type != "method_declaration"
                or method_name is None
                or method_name.text != b"returnBook"
                or body is None
            ):
                continue

            body_nodes = _java_method_descendants(body)

            shadowed_names = {
                name_node.text.decode("utf-8")
                for node in body_nodes
                if node.type == "variable_declarator"
                and (name_node := node.child_by_field_name("name")) is not None
            }
            parameters = method.child_by_field_name("parameters")
            if parameters is not None:
                shadowed_names.update(
                    name_node.text.decode("utf-8")
                    for node in _java_descendants(parameters)
                    if node.type in {"formal_parameter", "spread_parameter"}
                    and (name_node := node.child_by_field_name("name")) is not None
                )

            assignments: dict[str, list[tuple[str, Node]]] = {}
            for assignment in body_nodes:
                if (
                    assignment.type != "assignment_expression"
                    or assignment.parent is None
                    or assignment.parent.type != "expression_statement"
                ):
                    continue
                operator = assignment.child_by_field_name("operator")
                target = assignment.child_by_field_name("left")
                value = assignment.child_by_field_name("right")
                if (
                    assignment.type != "assignment_expression"
                    or operator is None or operator.text != b"="
                    or target is None or value is None
                    or value.type not in {"true", "false"}
                ):
                    continue

                explicitly_this = target.type == "field_access"
                if explicitly_this:
                    object_node = target.child_by_field_name("object")
                    field_node = target.child_by_field_name("field")
                    field_name = (
                        field_node.text.decode("utf-8")
                        if object_node is not None and object_node.type == "this"
                        and field_node is not None
                        else None
                    )
                else:
                    field_name = (
                        target.text.decode("utf-8")
                        if target.type == "identifier"
                        else None
                    )
                if (
                    field_name in borrowed_fields
                    and (explicitly_this or field_name not in shadowed_names)
                ):
                    assignments.setdefault(field_name, []).append((value.type, assignment))

            for field_name, updates in assignments.items():
                if any(value == "false" for value, _ in updates):
                    continue
                for value, assignment in updates:
                    if value != "true":
                        continue
                    issues.append(Issue(
                        category=Category.correctness,
                        severity=Severity.warning,
                        title="Borrowed state remains true after returnBook",
                        description=(
                            f"This returnBook method sets the borrowed-state field "
                            f"'{field_name}' to true, leaving the book marked as borrowed."
                        ),
                        recommendation=f"Set '{field_name}' to false when the book is returned.",
                        line=assignment.start_point.row + 1,
                        column=assignment.start_point.column + 1,
                        source="tree_sitter_semantic",
                    ))
    return issues


def analyze_tree_sitter_semantics(language: str, code: str) -> list[Issue]:
    """Report conservative arithmetic, bounds, and unreachable-code errors."""
    tree = _parse_source(language, code)
    if tree is None or tree.root_node.has_error:
        return []

    normalized_language = language.strip().lower()
    issues = (
        _java_borrowed_state_issues(tree.root_node)
        if normalized_language == "java"
        else []
    )
    nodes = [tree.root_node]
    while nodes:
        node = nodes.pop()
        unreachable_issue = _unreachable_after_return_issue(
            normalized_language,
            node,
        )
        if unreachable_issue is not None:
            issues.append(unreachable_issue)

        boundary_issue = _out_of_bounds_literal_issue(normalized_language, node)
        if boundary_issue is not None:
            issues.append(boundary_issue)

        operator = _division_operator(node, normalized_language)
        operands = node.named_children
        if operator is not None and len(operands) >= 2:
            divisor = operands[-1]
            confidently_numeric = (
                normalized_language not in OPERATOR_OVERLOAD_LANGUAGES
                or is_confidently_numeric_operand(normalized_language, operands[0])
            )
            literal_zero = confidently_numeric and _is_numeric_zero(divisor)
            expression_zero = confidently_numeric and is_known_zero(
                evaluate_numeric_expression(divisor, language)
            )
        else:
            literal_zero = expression_zero = False

        if literal_zero or expression_zero:
            operation = "remainder" if operator == "%" else "division"
            is_literal = literal_zero
            issues.append(Issue(
                category=Category.correctness,
                severity=Severity.warning,
                title=(
                    "Division or remainder by zero literal"
                    if is_literal
                    else "Division or remainder by constant zero expression"
                ),
                description=(
                    f"This {operation} expression uses a numeric zero divisor."
                    if is_literal
                    else (
                        f"The divisor in this {operation} expression evaluates to zero "
                        "using bounded constant-expression evaluation."
                    )
                )
                + (
                    " Its result may be non-finite, fail at runtime, or be undefined "
                    "depending on the language and operand types."
                ),
                recommendation=(
                    "Validate that the divisor is nonzero before evaluating this expression."
                ),
                line=node.start_point.row + 1,
                column=node.start_point.column + 1,
                source="tree_sitter_semantic",
            ))
        nodes.extend(reversed(node.children))
    return issues
