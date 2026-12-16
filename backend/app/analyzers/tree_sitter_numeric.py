"""Helpers for deciding when an overloaded division operand is provably numeric."""

from __future__ import annotations

import re

from tree_sitter import Node

from app.analyzers.abstract_value import Unknown, evaluate_numeric_expression


OPERATOR_OVERLOAD_LANGUAGES = frozenset({
    "cpp",
    "csharp",
    "kotlin",
    "python",
    "ruby",
    "rust",
    "swift",
})

_NUMERIC_LITERAL_TYPES = frozenset({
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
})
_IDENTIFIER_TYPES = frozenset({
    "identifier",
    "name",
    "simple_identifier",
    "variable_name",
})
_FUNCTION_TYPES = frozenset({
    "anonymous_function",
    "arrow_function",
    "closure_expression",
    "constructor_declaration",
    "function_declaration",
    "function_definition",
    "function_expression",
    "function_item",
    "lambda",
    "lambda_expression",
    "lambda_literal",
    "local_function_statement",
    "method",
    "method_declaration",
    "method_definition",
    "singleton_method",
})
_NUMERIC_TYPE_TOKENS = frozenset({
    "bool",
    "byte",
    "char",
    "complex",
    "cgfloat",
    "decimal",
    "double",
    "f16",
    "f32",
    "f64",
    "float",
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
    "int",
    "int32",
    "int64",
    "isize",
    "long",
    "nint",
    "nuint",
    "sbyte",
    "short",
    "size_t",
    "ssize_t",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
    "uint",
    "uint32",
    "uint64",
    "ulong",
    "ushort",
    "usize",
    "uint8_t",
    "uint16_t",
    "uint32_t",
    "uint64_t",
    "int8_t",
    "int16_t",
    "int32_t",
    "int64_t",
})
_NUMERIC_BASE_TYPES = frozenset({
    "bool",
    "byte",
    "char",
    "complex",
    "cgfloat",
    "decimal",
    "double",
    "f16",
    "f32",
    "f64",
    "float",
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
    "int",
    "int32",
    "int64",
    "isize",
    "nint",
    "nuint",
    "sbyte",
    "short",
    "size_t",
    "ssize_t",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
    "uint",
    "uint32",
    "uint64",
    "ulong",
    "ushort",
    "usize",
    "uint8_t",
    "uint16_t",
    "uint32_t",
    "uint64_t",
    "int8_t",
    "int16_t",
    "int32_t",
    "int64_t",
})
_BINDING_TYPES = frozenset({
    "assignment",
    "declaration",
    "let_declaration",
    "property_declaration",
    "variable_declaration",
    "variable_declarator",
})
_SCOPE_TYPES = frozenset({
    "block",
    "compound_statement",
    "function_body",
    "statement_block",
    "statements",
})
_NUMERIC_EXPRESSION_TYPES = frozenset({
    "binary_expression",
    "binary_operator",
})
_PARENTHESIS_TYPES = frozenset({
    "expression_list",
    "parenthesized",
    "parenthesized_expression",
    "tuple_expression",
})
_ARITHMETIC_OPERATORS = frozenset({"+", "-", "*", "/", "//", "%"})


def _is_numeric_type(node: Node) -> bool:
    type_text = node.text.decode("utf-8").strip().lstrip(":").strip()
    type_text = re.sub(r"\b(const|volatile|mut)\b", " ", type_text)
    type_text = type_text.replace("std::", "").replace("System.", "")
    if any(character in type_text for character in "*&[]"):
        return False
    tokens = re.findall(r"[A-Za-z_]\w*", type_text.lower())
    return bool(tokens) and all(
        token in _NUMERIC_TYPE_TOKENS or token in {"signed", "unsigned"}
        for token in tokens
    ) and any(token in _NUMERIC_BASE_TYPES for token in tokens)


def _contains_identifier(node: Node, name: str) -> bool:
    return any(
        candidate.type in _IDENTIFIER_TYPES
        and candidate.text.decode("utf-8") == name
        for candidate in _walk(node)
    )


def _walk(node: Node):
    yield node
    for child in node.named_children:
        yield from _walk(child)


def _function_ancestor(node: Node) -> Node | None:
    current = node.parent
    while current is not None:
        if current.type in _FUNCTION_TYPES:
            return current
        current = current.parent
    return None


def _function_nodes(function: Node):
    pending = [function]
    while pending:
        current = pending.pop()
        yield current
        pending.extend(
            child
            for child in reversed(current.named_children)
            if child.type not in _FUNCTION_TYPES
        )


def _scope_node(node: Node, function: Node) -> Node:
    current = node.parent
    while current is not None and current != function:
        if current.type in _SCOPE_TYPES:
            return current
        current = current.parent
    return function


def _scope_is_visible(binding_scope: Node, use_scope: Node, function: Node) -> bool:
    current: Node | None = use_scope
    while current is not None:
        if current == binding_scope:
            return True
        if current == function:
            break
        current = current.parent
    return False


def _has_numeric_binding(language: str, node: Node) -> bool:
    name = node.text.decode("utf-8")
    function = _function_ancestor(node)
    if function is None:
        return False

    use_scope = _scope_node(node, function)
    bindings = []
    for current in _function_nodes(function):
        is_parameter = (
            "parameter" in current.type
            and current.type not in {
                "parameter_list",
                "parameters",
                "type_parameter",
                "type_parameters",
            }
        )
        if not is_parameter and current.type not in _BINDING_TYPES:
            continue
        if (
            not _contains_identifier(current, name)
            or current.start_byte > node.start_byte
        ):
            continue
        binding_scope = function if is_parameter else _scope_node(current, function)
        if not _scope_is_visible(binding_scope, use_scope, function):
            continue
        is_numeric = any(
            not _contains_identifier(child, name) and _is_numeric_type(child)
            for child in current.named_children
        )
        if not is_numeric and current.type == "assignment":
            value = (
                current.child_by_field_name("right")
                or current.child_by_field_name("value")
                or (current.named_children[-1] if current.named_children else None)
            )
            is_numeric = (
                value is not None
                and not isinstance(evaluate_numeric_expression(value, language), Unknown)
            )
        bindings.append((current.start_byte, is_numeric))
    return bool(bindings) and max(bindings, key=lambda binding: binding[0])[1]


def is_confidently_numeric_operand(language: str, node: Node | None) -> bool:
    """Return whether an operand is numeric by syntax or an explicit parameter type."""
    while node is not None and node.type in _PARENTHESIS_TYPES:
        if len(node.named_children) != 1:
            return False
        node = node.named_children[0]
    if node is None:
        return False
    if node.type in _NUMERIC_LITERAL_TYPES:
        return True
    if node.type in _IDENTIFIER_TYPES:
        return _has_numeric_binding(language, node)
    if node.type in _NUMERIC_EXPRESSION_TYPES:
        operators = [
            child.text.decode("utf-8")
            for child in node.children
            if not child.is_named
            and child.text.decode("utf-8") in _ARITHMETIC_OPERATORS
        ]
        return (
            len(node.named_children) == 2
            and len(operators) == 1
            and all(
                is_confidently_numeric_operand(language, child)
                for child in node.named_children
            )
        )
    return False
