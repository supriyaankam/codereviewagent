import unittest

from app.services.code_analyzer import analyze_code
from app.services.quality_score import calculate_quality_score


LANGUAGE_CASES = {
    "python": {
        "valid": "def ratio(dividend):\n    return dividend / 7\n",
        "bug": "def ratio(dividend: int):\n    return dividend / 0\n",
        "invalid": "def ratio(:\n    return 7\n",
    },
    "javascript": {
        "valid": "function ratio(dividend) { return dividend / 7; }",
        "bug": "function ratio(dividend) { return dividend / 0; }",
        "invalid": "function ratio( {",
    },
    "typescript": {
        "valid": "function ratio(dividend: number): number { return dividend / 7; }",
        "bug": "function ratio(dividend: number): number { return dividend / 0; }",
        "invalid": "function ratio(dividend: number { return dividend; }",
    },
    "java": {
        "valid": "class Ratio { double divide(double dividend) { return dividend / 7; } }",
        "bug": "class Ratio { double divide(double dividend) { return dividend / 0; } }",
        "invalid": "class Ratio { double divide( { } }",
    },
    "c": {
        "valid": "double ratio(double dividend) { return dividend / 7; }",
        "bug": "double ratio(double dividend) { return dividend / 0; }",
        "invalid": "double ratio( {",
    },
    "cpp": {
        "valid": "double ratio(double dividend) { return dividend / 7; }",
        "bug": "double ratio(double dividend) { return dividend / 0; }",
        "invalid": "double ratio( {",
    },
    "csharp": {
        "valid": "class Ratio { double Divide(double dividend) { return dividend / 7; } }",
        "bug": "class Ratio { double Divide(double dividend) { return dividend / 0; } }",
        "invalid": "class Ratio { double Divide( { } }",
    },
    "go": {
        "valid": "package main\nfunc ratio(dividend int) int { return dividend / 7 }\n",
        "bug": "package main\nfunc ratio(dividend int) int { return dividend / 0 }\n",
        "invalid": "package main\nfunc ratio( {",
    },
    "rust": {
        "valid": "fn ratio(dividend: i32) -> i32 { dividend / 7 }",
        "bug": "fn ratio(dividend: i32) -> i32 { dividend / 0 }",
        "invalid": "fn ratio( {",
    },
    "ruby": {
        "valid": "def ratio(dividend)\n  dividend / 7\nend\n",
        "bug": "def ratio(dividend)\n  1 / 0\nend\n",
        "invalid": "def ratio(\n",
    },
    "php": {
        "valid": "<?php function ratio($dividend) { return $dividend / 7; }",
        "bug": "<?php function ratio($dividend) { return $dividend / 0; }",
        "invalid": "<?php function ratio( {",
    },
    "swift": {
        "valid": "func ratio(_ dividend: Int) -> Int { dividend / 7 }",
        "bug": "func ratio(_ dividend: Int) -> Int { dividend / 0 }",
        "invalid": "func ratio( {",
    },
    "kotlin": {
        "valid": "fun ratio(dividend: Int): Int { dividend / 7 }",
        "bug": "fun ratio(dividend: Int): Int { dividend / 0 }",
        "invalid": "fun ratio( {",
    },
}

LITERAL_BOUNDARY_CASES = {
    "typescript": (
        "const chosen = [3, 5][2];",
        "const chosen = [3, 5][1];",
        "function choose(position: number) { return [3, 5][position]; }",
        "[3, 5]",
    ),
    "java": (
        "class Bounds { int choose() { return new int[]{3, 5}[2]; } }",
        "class Bounds { int choose() { return new int[]{3, 5}[1]; } }",
        "class Bounds { int choose(int position) { return new int[]{3, 5}[position]; } }",
        "new int[]{3, 5}",
    ),
    "c": (
        "int choose() { return ((int[]){3, 5})[2]; }",
        "int choose() { return ((int[]){3, 5})[1]; }",
        "int choose(int position) { return ((int[]){3, 5})[position]; }",
        "((int[]){3, 5})",
    ),
    "csharp": (
        "class Bounds { int Choose() { return new int[] {3, 5}[2]; } }",
        "class Bounds { int Choose() { return new int[] {3, 5}[1]; } }",
        "class Bounds { int Choose(int position) { return new int[] {3, 5}[position]; } }",
        "new int[] {3, 5}",
    ),
    "go": (
        "package main\nfunc choose() int { return []int{3, 5}[2] }",
        "package main\nfunc choose() int { return []int{3, 5}[1] }",
        "package main\nfunc choose(position int) int { return []int{3, 5}[position] }",
        "[]int{3, 5}",
    ),
    "rust": (
        "fn choose() -> i32 { ([3, 5])[2] }",
        "fn choose() -> i32 { ([3, 5])[1] }",
        "fn choose(position: usize) -> i32 { ([3, 5])[position] }",
        "([3, 5])",
    ),
    "ruby": (
        "def choose; [3, 5][2]; end",
        "def choose; [3, 5][1]; end",
        "def choose(position); [3, 5][position]; end",
        "[3, 5]",
    ),
    "php": (
        "<?php return [3, 5][2];",
        "<?php return [3, 5][1];",
        "<?php function choose($position) { return [3, 5][$position]; }",
        "[3, 5]",
    ),
}

UNREACHABLE_AFTER_RETURN_CASES = {
    "javascript": (
        'function execute() {\n  return 7;\n  console.log("dead");\n  console.log("also dead");\n}\n',
        'function execute(flag) {\n  if (flag) return 7;\n  console.log("reachable");\n  return 0;\n}\n',
        'console.log("dead")',
    ),
    "typescript": (
        'function execute(): number {\n  return 7;\n  console.log("dead");\n  console.log("also dead");\n}\n',
        'function execute(flag: boolean): number {\n  if (flag) return 7;\n  console.log("reachable");\n  return 0;\n}\n',
        'console.log("dead")',
    ),
    "java": (
        'class Runner {\n  int execute() {\n    return 7;\n    System.out.println("dead");\n    System.out.println("also dead");\n  }\n}\n',
        'class Runner {\n  int execute(boolean flag) {\n    if (flag) return 7;\n    System.out.println("reachable");\n    return 0;\n  }\n}\n',
        'System.out.println("dead")',
    ),
    "csharp": (
        'class Runner {\n  int Execute() {\n    return 7;\n    System.Console.WriteLine("dead");\n    System.Console.WriteLine("also dead");\n  }\n}\n',
        'class Runner {\n  int Execute(bool flag) {\n    if (flag) return 7;\n    System.Console.WriteLine("reachable");\n    return 0;\n  }\n}\n',
        'System.Console.WriteLine("dead")',
    ),
    "c": (
        'int execute(void) {\n  int state = 0;\n  return 7;\n  state = 2;\n  state = 3;\n}\n',
        'int execute(int flag) {\n  if (flag) return 7;\n  flag = 2;\n  return flag;\n}\n',
        'state = 2',
    ),
    "cpp": (
        'int execute() {\n  int state = 0;\n  return 7;\n  state = 2;\n  state = 3;\n}\n',
        'int execute(int flag) {\n  if (flag) return 7;\n  flag = 2;\n  return flag;\n}\n',
        'state = 2',
    ),
    "go": (
        'package main\nfunc execute() int {\n  return 7\n  panic("dead")\n  panic("also dead")\n}\n',
        'package main\nfunc execute(flag bool) int {\n  if flag { return 7 }\n  return 0\n}\n',
        'panic("dead")',
    ),
    "rust": (
        'fn execute() -> i32 {\n  return 7;\n  panic!("dead");\n  panic!("also dead");\n}\n',
        'fn execute(flag: bool) -> i32 {\n  if flag { return 7; }\n  0\n}\n',
        'panic!("dead")',
    ),
    "ruby": (
        'def execute\n  return 7\n  puts "dead"\n  puts "also dead"\nend\n',
        'def execute(flag)\n  return 7 if flag\n  puts "reachable"\n  0\nend\n',
        'puts "dead"',
    ),
    "php": (
        '<?php\nfunction execute() {\n  return 7;\n  echo "dead";\n  echo "also dead";\n}\n',
        '<?php\nfunction execute($flag) {\n  if ($flag) return 7;\n  echo "reachable";\n  return 0;\n}\n',
        'echo "dead"',
    ),
    "swift": (
        'func execute() -> Int {\n  return 7\n  fatalError("dead")\n  fatalError("also dead")\n}\n',
        'func execute(_ flag: Bool) -> Int {\n  if flag { return 7 }\n  return 0\n}\n',
        'fatalError("dead")',
    ),
    "kotlin": (
        'fun execute(): Int {\n  return 7\n  error("dead")\n  error("also dead")\n}\n',
        'fun execute(flag: Boolean): Int {\n  if (flag) return 7\n  return 0\n}\n',
        'error("dead")',
    ),
}

RETURN_AT_BLOCK_END_CASES = {
    "javascript": "function execute() {\n  return 7;\n}\n",
    "typescript": "function execute(): number {\n  return 7;\n}\n",
    "java": "class Runner { int execute() { return 7; } }\n",
    "csharp": "class Runner { int Execute() { return 7; } }\n",
    "c": "int execute(void) { return 7; }\n",
    "cpp": "int execute() { return 7; }\n",
    "go": "package main\nfunc execute() int { return 7 }\n",
    "rust": "fn execute() -> i32 { return 7; }\n",
    "ruby": "def execute\n  return 7\nend\n",
    "php": "<?php function execute() { return 7; }\n",
    "swift": "func execute() -> Int { return 7 }\n",
    "kotlin": "fun execute(): Int { return 7 }\n",
}

CONSTANT_COMPARISON_CASES = {
    "python": (
        "def compare():\n    if 1 < 2:\n        return 1\n    return 0\n",
        "def compare():\n    if 2 < 1:\n        return 1\n    return 0\n",
        "1 < 2",
        "2 < 1",
    ),
    "javascript": (
        "function compare() { if (1 < 2) return 1; return 0; }",
        "function compare() { if (2 < 1) return 1; return 0; }",
        "1 < 2",
        "2 < 1",
    ),
    "typescript": (
        "function compare(): number { if (1 < 2) return 1; return 0; }",
        "function compare(): number { if (2 < 1) return 1; return 0; }",
        "1 < 2",
        "2 < 1",
    ),
    "java": (
        "class Compare { int run() { if (1 < 2) return 1; return 0; } }",
        "class Compare { int run() { if (2 < 1) return 1; return 0; } }",
        "1 < 2",
        "2 < 1",
    ),
    "csharp": (
        "class Compare { int Run() { if (1 < 2) return 1; return 0; } }",
        "class Compare { int Run() { if (2 < 1) return 1; return 0; } }",
        "1 < 2",
        "2 < 1",
    ),
    "c": (
        "int compare(void) { if (1 < 2) return 1; return 0; }",
        "int compare(void) { if (2 < 1) return 1; return 0; }",
        "1 < 2",
        "2 < 1",
    ),
    "cpp": (
        "int compare() { if (1 < 2) return 1; return 0; }",
        "int compare() { if (2 < 1) return 1; return 0; }",
        "1 < 2",
        "2 < 1",
    ),
    "go": (
        "package main\nfunc compare() int { if 1 < 2 { return 1 }; return 0 }\n",
        "package main\nfunc compare() int { if 2 < 1 { return 1 }; return 0 }\n",
        "1 < 2",
        "2 < 1",
    ),
    "rust": (
        "fn compare() -> i32 { if 1 < 2 { return 1; } 0 }",
        "fn compare() -> i32 { if 2 < 1 { return 1; } 0 }",
        "1 < 2",
        "2 < 1",
    ),
    "php": (
        "<?php function compare() { if (1 < 2) return 1; return 0; }",
        "<?php function compare() { if (2 < 1) return 1; return 0; }",
        "1 < 2",
        "2 < 1",
    ),
    "kotlin": (
        "fun compare(): Int { if (1 < 2) return 1; return 0 }",
        "fun compare(): Int { if (2 < 1) return 1; return 0 }",
        "1 < 2",
        "2 < 1",
    ),
}

KNOWN_VARIABLE_CONDITION_CASES = {
    "python": (
        "def compare():\n    cutoff = 2\n    if cutoff > 1:\n        return 1\n    return 0\n",
        "def compare():\n    cutoff = 2\n    if cutoff < 1:\n        return 1\n    return 0\n",
        "cutoff > 1",
        "cutoff < 1",
    ),
    "javascript": (
        "function compare() { const cutoff = 2; if (cutoff > 1) return 1; return 0; }",
        "function compare() { const cutoff = 2; if (cutoff < 1) return 1; return 0; }",
        "cutoff > 1",
        "cutoff < 1",
    ),
    "typescript": (
        "function compare(): number { const cutoff: number = 2; if (cutoff > 1) return 1; return 0; }",
        "function compare(): number { const cutoff: number = 2; if (cutoff < 1) return 1; return 0; }",
        "cutoff > 1",
        "cutoff < 1",
    ),
    "java": (
        "class Compare { int run() { int cutoff = 2; if (cutoff > 1) return 1; return 0; } }",
        "class Compare { int run() { int cutoff = 2; if (cutoff < 1) return 1; return 0; } }",
        "cutoff > 1",
        "cutoff < 1",
    ),
    "c": (
        "int compare(void) { int cutoff = 2; if (cutoff > 1) return 1; return 0; }",
        "int compare(void) { int cutoff = 2; if (cutoff < 1) return 1; return 0; }",
        "cutoff > 1",
        "cutoff < 1",
    ),
    "go": (
        "package main\nfunc compare() int { cutoff := 2; if cutoff > 1 { return 1 }; return 0 }\n",
        "package main\nfunc compare() int { cutoff := 2; if cutoff < 1 { return 1 }; return 0 }\n",
        "cutoff > 1",
        "cutoff < 1",
    ),
    "rust": (
        "fn compare() -> i32 { let cutoff = 2; if cutoff > 1 { return 1; } 0 }",
        "fn compare() -> i32 { let cutoff = 2; if cutoff < 1 { return 1; } 0 }",
        "cutoff > 1",
        "cutoff < 1",
    ),
    "php": (
        "<?php function compare() { $cutoff = 2; if ($cutoff > 1) return 1; return 0; }",
        "<?php function compare() { $cutoff = 2; if ($cutoff < 1) return 1; return 0; }",
        "$cutoff > 1",
        "$cutoff < 1",
    ),
    "kotlin": (
        "fun compare(): Int { val cutoff = 2; if (cutoff > 1) return 1; return 0 }",
        "fun compare(): Int { val cutoff = 2; if (cutoff < 1) return 1; return 0 }",
        "cutoff > 1",
        "cutoff < 1",
    ),
}

UNINITIALIZED_LOCAL_CASES = {
    "c": (
        "int read_value(void) {\n    int value;\n    return value;\n}\n",
        "return value",
        "int read_value(void) {\n    int value;\n    value = 5;\n    return value;\n}\n",
        "int read_value(int value) {\n    return value;\n}\n",
    ),
    "java": (
        "class Reader {\n    int read() {\n        int value;\n        return value;\n    }\n}\n",
        "return value",
        "class Reader {\n    int read() {\n        int value;\n        value = 5;\n        return value;\n    }\n}\n",
        "class Reader {\n    int read(int value) {\n        return value;\n    }\n}\n",
    ),
    "csharp": (
        "class Reader {\n    int Read() {\n        int value;\n        return value;\n    }\n}\n",
        "return value",
        "class Reader {\n    int Read() {\n        int value;\n        value = 5;\n        return value;\n    }\n}\n",
        "class Reader {\n    int Read(int value) {\n        return value;\n    }\n}\n",
    ),
    "rust": (
        "fn read_value() -> i32 {\n    let value: i32;\n    value\n}\n",
        "value\n}",
        "fn read_value() -> i32 {\n    let mut value: i32;\n    value = 5;\n    value\n}\n",
        "fn read_value(value: i32) -> i32 {\n    value\n}\n",
    ),
    "swift": (
        "func readValue() -> Int {\n    var value: Int\n    return value\n}\n",
        "return value",
        "func readValue() -> Int {\n    var value: Int\n    value = 5\n    return value\n}\n",
        "func readValue(_ value: Int) -> Int {\n    return value\n}\n",
    ),
    "kotlin": (
        "fun readValue(): Int {\n    var value: Int\n    return value\n}\n",
        "return value",
        "fun readValue(): Int {\n    var value: Int\n    value = 5\n    return value\n}\n",
        "fun readValue(value: Int): Int {\n    return value\n}\n",
    ),
}

UNUSED_ASSIGNMENT_CASES = {
    "c": (
        "int calculate(void) {\n    int value = 10;\n    value = 20;\n    return value;\n}\n",
        "int value = 10",
        "int calculate(void) {\n    int value = 10;\n    return 0;\n}\n",
        "int value = 10",
        "int calculate(void) {\n    int value = 10;\n    return value + 1;\n}\n",
    ),
    "java": (
        "class Sample {\n    int calculate() {\n        int value = 10;\n        value = 20;\n        return value;\n    }\n}\n",
        "int value = 10",
        "class Sample {\n    int calculate() {\n        int value = 10;\n        return 0;\n    }\n}\n",
        "int value = 10",
        "class Sample {\n    int calculate() {\n        int value = 10;\n        return value + 1;\n    }\n}\n",
    ),
    "csharp": (
        "class Sample {\n    int Calculate() {\n        int value = 10;\n        value = 20;\n        return value;\n    }\n}\n",
        "int value = 10",
        "class Sample {\n    int Calculate() {\n        int value = 10;\n        return 0;\n    }\n}\n",
        "int value = 10",
        "class Sample {\n    int Calculate() {\n        int value = 10;\n        return value + 1;\n    }\n}\n",
    ),
    "go": (
        "package sample\nfunc calculate() int {\n    value := 10\n    value = 20\n    return value\n}\n",
        "value := 10",
        "package sample\nfunc calculate() int {\n    value := 10\n    return 0\n}\n",
        "value := 10",
        "package sample\nfunc calculate() int {\n    value := 10\n    return value + 1\n}\n",
    ),
    "rust": (
        "fn calculate() -> i32 {\n    let mut value = 10;\n    value = 20;\n    value\n}\n",
        "let mut value = 10",
        "fn calculate() -> i32 {\n    let value = 10;\n    0\n}\n",
        "let value = 10",
        "fn calculate() -> i32 {\n    let value = 10;\n    value + 1\n}\n",
    ),
    "swift": (
        "func calculate() -> Int {\n    var value = 10\n    value = 20\n    return value\n}\n",
        "var value = 10",
        "func calculate() -> Int {\n    let value = 10\n    return 0\n}\n",
        "let value = 10",
        "func calculate() -> Int {\n    let value = 10\n    return value + 1\n}\n",
    ),
    "kotlin": (
        "fun calculate(): Int {\n    var value = 10\n    value = 20\n    return value\n}\n",
        "var value = 10",
        "fun calculate(): Int {\n    val value = 10\n    return 0\n}\n",
        "val value = 10",
        "fun calculate(): Int {\n    val value = 10\n    return value + 1\n}\n",
    ),
}

BRANCH_STATE_FORMATS = {
    "c": (
        "int calculate(int flag) {\n",
        "    int value;\n",
        "    if (flag) {{ {then_branch} }}{else_branch}\n",
        "    return 10 / value;\n}\n",
    ),
    "java": (
        "class Sample {\n    int calculate(boolean flag) {\n",
        "        int value;\n",
        "        if (flag) {{ {then_branch} }}{else_branch}\n",
        "        return 10 / value;\n    }\n}\n",
    ),
    "csharp": (
        "class Sample {\n    int Calculate(bool flag) {\n",
        "        int value;\n",
        "        if (flag) {{ {then_branch} }}{else_branch}\n",
        "        return 10 / value;\n    }\n}\n",
    ),
    "go": (
        "package main\nfunc calculate(flag bool) int {\n",
        "    var value int\n",
        "    if flag {{ {then_branch} }}{else_branch}\n",
        "    return 10 / value\n}\n",
    ),
    "rust": (
        "fn calculate(flag: bool) -> i32 {\n",
        "    let value: i32;\n",
        "    if flag {{ {then_branch} }}{else_branch}\n",
        "    10 / value\n}\n",
    ),
    "kotlin": (
        "fun calculate(flag: Boolean): Int {\n",
        "    var value: Int\n",
        "    if (flag) {{ {then_branch} }}{else_branch}\n",
        "    return 10 / value\n}\n",
    ),
}


def _branch_source(language, then_branch, else_branch):
    prefix, declaration, control, suffix = BRANCH_STATE_FORMATS[language]
    else_clause = f" else {{ {else_branch} }}" if else_branch is not None else ""
    return (
        prefix
        + declaration
        + control.format(then_branch=then_branch, else_branch=else_clause)
        + suffix
    )


class LanguageRegressionMatrixTests(unittest.TestCase):
    def test_valid_programs_parse_for_every_supported_language(self):
        for language, cases in LANGUAGE_CASES.items():
            with self.subTest(language=language):
                result = analyze_code(language, cases["valid"])
                self.assertTrue(result["supported"])
                self.assertFalse(result["has_syntax_error"])

    def test_zero_division_and_safe_division_are_consistent_across_parsers(self):
        for language, cases in LANGUAGE_CASES.items():
            with self.subTest(language=language):
                buggy = analyze_code(language, cases["bug"])
                safe = analyze_code(language, cases["valid"])
                zero_findings = [
                    issue for issue in buggy["issues"]
                    if issue["title"] == "Division or remainder by zero literal"
                ]
                safe_findings = [
                    issue for issue in safe["issues"]
                    if issue["title"] == "Division or remainder by zero literal"
                ]

                self.assertTrue(buggy["supported"])
                self.assertEqual(len(zero_findings), 1)
                self.assertEqual(safe_findings, [])

    def test_parser_failures_are_reported_for_every_supported_language(self):
        for language, cases in LANGUAGE_CASES.items():
            with self.subTest(language=language):
                result = analyze_code(language, cases["invalid"])

                self.assertTrue(result["supported"])
                self.assertTrue(result["has_syntax_error"])
                self.assertTrue(any(
                    issue["category"] == "syntax"
                    and issue["line"] > 0
                    for issue in result["issues"]
                ))

    def test_language_specific_syntax_is_not_silently_accepted_as_javascript(self):
        typescript = analyze_code("typescript", "const units: number = 4;")
        javascript = analyze_code("javascript", "const units: number = 4;")

        self.assertTrue(typescript["supported"])
        self.assertFalse(typescript["has_syntax_error"])
        self.assertTrue(javascript["supported"])
        self.assertTrue(javascript["has_syntax_error"])

    def test_unsupported_language_does_not_claim_parser_findings(self):
        result = analyze_code("Other", "let total = dividend / 0;")

        self.assertFalse(result["supported"])
        self.assertFalse(any(
            issue["title"] == "Division or remainder by zero literal"
            for issue in result["issues"]
        ))

    def test_boundary_adapters_report_known_out_of_range_indexes_and_accept_valid_ones(self):
        cpp_bug = analyze_code(
            "cpp",
            "void read() { int buffer[2] = {}; buffer[2] = 9; }",
        )
        cpp_safe = analyze_code(
            "cpp",
            "void read() { int buffer[2] = {}; buffer[1] = 9; }",
        )
        js_bug = analyze_code("javascript", "const selected = [4, 8][2];")
        js_safe = analyze_code("javascript", "const selected = [4, 8][1];")

        self.assertTrue(any(
            issue["title"] == "Array index out of bounds"
            for issue in cpp_bug["issues"]
        ))
        self.assertFalse(any(
            issue["title"] == "Array index out of bounds"
            for issue in cpp_safe["issues"]
        ))
        self.assertTrue(any(
            issue["title"] == "Array index may be out of range"
            for issue in js_bug["issues"]
        ))
        self.assertFalse(any(
            issue["title"] == "Array index may be out of range"
            for issue in js_safe["issues"]
        ))

    def test_literal_collection_bounds_are_reported_only_for_constant_out_of_range_indexes(self):
        for language, (bug_source, valid_source, dynamic_source, collection_text) in LITERAL_BOUNDARY_CASES.items():
            with self.subTest(language=language, case="out of range"):
                result = analyze_code(language, bug_source)
                findings = [
                    issue for issue in result["issues"]
                    if issue["title"] == "Array index out of bounds"
                ]
                self.assertTrue(result["supported"])
                self.assertFalse(result["has_syntax_error"])
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0]["category"], "correctness")
                self.assertEqual(findings[0]["severity"], "warning")
                start = bug_source.index(collection_text)
                line_start = bug_source.rfind("\n", 0, start) + 1
                self.assertEqual(
                    findings[0]["line"],
                    bug_source.count("\n", 0, start) + 1,
                )
                self.assertEqual(findings[0]["column"], start - line_start + 1)
                score = calculate_quality_score(
                    bug_source,
                    language,
                    [],
                    findings,
                )
                self.assertLess(score["score"], 100)
                self.assertTrue(any("Array index out of bounds" in factor for factor in score["factors"]))

            with self.subTest(language=language, case="in range"):
                result = analyze_code(language, valid_source)
                self.assertFalse(any(
                    issue["title"] == "Array index out of bounds"
                    for issue in result["issues"]
                ))

            with self.subTest(language=language, case="dynamic"):
                result = analyze_code(language, dynamic_source)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Array index out of bounds"
                    for issue in result["issues"]
                ))

    def test_spread_and_keyed_literals_are_not_counted_as_sequential_arrays(self):
        cases = (
            ("typescript", "const chosen = [...values, 7][2];"),
            ("csharp", "class Bounds { int Choose(int[] values) { return new int[] {..values, 7}[2]; } }"),
            ("go", "package main\nfunc choose() int { return []int{1: 5, 2: 6}[2] }"),
            ("go", "package main\nfunc choose() int { return [3]int{3, 5}[2] }"),
            ("php", "<?php return [2 => 10, 3 => 20][2];"),
            ("php", "<?php function choose($values) { return [...$values, 7][2]; }"),
            ("c", "int choose() { return ((int[3]){3, 5})[2]; }"),
            ("rust", "fn choose() -> i32 { ([3; 3])[2] }"),
        )
        for language, source in cases:
            with self.subTest(language=language):
                result = analyze_code(language, source)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Array index out of bounds"
                    for issue in result["issues"]
                ))

    def test_large_source_is_analyzed_without_losing_parser_support(self):
        source = "\n".join(
            f"function transform{index}(input{index}) {{ return input{index} / 7; }}"
            for index in range(300)
        )

        result = analyze_code("javascript", source)

        self.assertTrue(result["supported"])
        self.assertFalse(result["has_syntax_error"])

    def test_unreachable_statement_after_return_is_reported_once_with_exact_location(self):
        for language, (source, _, marker) in UNREACHABLE_AFTER_RETURN_CASES.items():
            with self.subTest(language=language):
                result = analyze_code(language, source)
                findings = [
                    issue for issue in result["issues"]
                    if issue["title"] == "Unreachable code after return"
                ]

                self.assertTrue(result["supported"])
                self.assertFalse(result["has_syntax_error"])
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0]["category"], "correctness")
                self.assertEqual(findings[0]["severity"], "warning")
                position = source.index(marker)
                line_start = source.rfind("\n", 0, position) + 1
                self.assertEqual(
                    findings[0]["line"],
                    source.count("\n", 0, position) + 1,
                )
                self.assertEqual(findings[0]["column"], position - line_start + 1)

                score = calculate_quality_score(
                    source,
                    language,
                    [],
                    findings,
                )
                self.assertEqual(score["score"], 95)
                self.assertEqual(
                    sum("points (" in factor for factor in score["factors"]),
                    1,
                )

    def test_conditional_return_and_return_at_block_end_are_not_reported(self):
        for language, (_, safe_source, _) in UNREACHABLE_AFTER_RETURN_CASES.items():
            with self.subTest(language=language, case="conditional return"):
                result = analyze_code(language, safe_source)
                self.assertTrue(result["supported"])
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Unreachable code after return"
                    for issue in result["issues"]
                ))

            with self.subTest(language=language, case="return at block end"):
                result = analyze_code(
                    language,
                    RETURN_AT_BLOCK_END_CASES[language],
                )
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Unreachable code after return"
                    for issue in result["issues"]
                ))

    def test_python_unreachable_detection_remains_owned_by_pylint(self):
        source = 'def execute():\n    return 7\n    print("dead")\n'
        result = analyze_code("python", source)
        findings = [
            issue for issue in result["issues"]
            if "unreachable" in issue["title"].lower()
        ]

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["line"], 3)

    def test_constant_literal_comparisons_are_reported_with_locations_and_one_penalty(self):
        for language, (true_source, false_source, true_marker, false_marker) in CONSTANT_COMPARISON_CASES.items():
            cases = (
                (true_source, true_marker, "Condition is always true"),
                (false_source, false_marker, "Condition is always false"),
            )
            for source, marker, title in cases:
                with self.subTest(language=language, title=title):
                    result = analyze_code(language, source)
                    findings = [
                        issue for issue in result["issues"]
                        if issue["title"].startswith("Condition is always ")
                    ]
                    self.assertTrue(result["supported"])
                    self.assertFalse(result["has_syntax_error"])
                    self.assertEqual(len(findings), 1)
                    self.assertEqual(findings[0]["title"], title)
                    self.assertEqual(findings[0]["category"], "correctness")
                    self.assertEqual(findings[0]["severity"], "warning")
                    position = source.index(marker)
                    line_start = source.rfind("\n", 0, position) + 1
                    self.assertEqual(
                        findings[0]["line"],
                        source.count("\n", 0, position) + 1,
                    )
                    self.assertEqual(
                        findings[0]["column"],
                        position - line_start + 1,
                    )
                    score = calculate_quality_score(
                        source,
                        language,
                        [],
                        findings,
                    )
                    self.assertEqual(score["score"], 95)
                    self.assertEqual(
                        sum("points (" in factor for factor in score["factors"]),
                        1,
                    )

    def test_known_numeric_variables_are_evaluated_conservatively(self):
        for language, (true_source, false_source, true_marker, false_marker) in KNOWN_VARIABLE_CONDITION_CASES.items():
            for source, marker, title in (
                (true_source, true_marker, "Condition is always true"),
                (false_source, false_marker, "Condition is always false"),
            ):
                with self.subTest(language=language, title=title):
                    result = analyze_code(language, source)
                    findings = [
                        issue for issue in result["issues"]
                        if issue["title"].startswith("Condition is always ")
                    ]
                    self.assertFalse(result["has_syntax_error"])
                    self.assertEqual(len(findings), 1)
                    self.assertEqual(findings[0]["title"], title)
                    position = source.index(marker)
                    line_start = source.rfind("\n", 0, position) + 1
                    self.assertEqual(
                        findings[0]["column"],
                        position - line_start + 1,
                    )

    def test_dynamic_unknown_and_unsupported_comparisons_are_not_reported(self):
        cases = (
            ("javascript", "function check(limit) { if (limit < 3) return 1; return 0; }"),
            ("python", "def check(limit):\n    if limit < 3:\n        return 1\n    return 0\n"),
            ("go", "package main\nfunc check(limit int) int { if limit < 3 { return 1 }; return 0 }\n"),
            ("javascript", "function check() { const limit = getLimit(); if (limit < 3) return 1; return 0; }"),
            ("javascript", "function check(flag) { let limit = 2; if (flag) { limit = 4; } if (limit < 3) return 1; return 0; }"),
            ("javascript", "function check() { if (nextLimit() < 3) return 1; return 0; }"),
            ("javascript", "function check() { let limit; if ((limit = 2) < 3) return 1; return 0; }"),
            ("go", "package main\nfunc check() int { a := 2; b := 3.0; if a < b { return 1 }; return 0 }\n"),
            ("rust", "fn check() -> i32 { let a: i32 = 2; let b: f64 = 3.0; if a < b { return 1; } 0 }"),
            ("kotlin", "fun check(): Int { val a = 2; val b = 3.0; if (a < b) return 1; return 0 }"),
            ("python", "def check():\n    if 1 is 1:\n        return 1\n    return 0\n"),
            ("ruby", "def check\n  if 1 < 2\n    return 1\n  end\n  0\nend"),
            ("swift", "func check() -> Int { if 1 < 2 { return 1 }; return 0 }"),
            (
                "cpp",
                "struct Scalar { Scalar(int value) : value(value) {} int value; };\n"
                "bool operator<(const Scalar& left, const Scalar& right) { return left.value > right.value; }\n"
                "int check() { Scalar limit = 2; if (limit < 3) return 1; return 0; }\n",
            ),
            (
                "csharp",
                "struct Scalar {\n"
                "  public int Value;\n"
                "  public Scalar(int value) { Value = value; }\n"
                "  public static implicit operator Scalar(int value) { return new Scalar(value); }\n"
                "  public static bool operator <(Scalar left, Scalar right) { return left.Value < right.Value; }\n"
                "  public static bool operator >(Scalar left, Scalar right) { return left.Value > right.Value; }\n"
                "}\n"
                "class Check { int Run() { Scalar limit = 2; if (limit < 3) return 1; return 0; } }\n",
            ),
        )
        for language, source in cases:
            with self.subTest(language=language, source=source):
                result = analyze_code(language, source)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"].startswith("Condition is always ")
                    for issue in result["issues"]
                ))

    def test_constant_comparisons_in_loop_conditions_are_reported(self):
        cases = (
            ("python", "def repeat():\n    while 1 < 2:\n        break\n", "1 < 2"),
            ("javascript", "function repeat() { while (1 < 2) { break; } }", "1 < 2"),
            ("csharp", "class Repeat { void Run() { while (1 < 2) { break; } } }", "1 < 2"),
            ("cpp", "void repeat() { while (1 < 2) { break; } }", "1 < 2"),
            ("go", "package main\nfunc repeat() { for 1 < 2 { break } }\n", "1 < 2"),
            ("rust", "fn repeat() { while 1 < 2 { break; } }", "1 < 2"),
            ("php", "<?php function repeat() { while (1 < 2) { break; } }", "1 < 2"),
            ("kotlin", "fun repeat() { while (1 < 2) { break } }", "1 < 2"),
        )
        for language, source, marker in cases:
            with self.subTest(language=language):
                result = analyze_code(language, source)
                findings = [
                    issue for issue in result["issues"]
                    if issue["title"] == "Condition is always true"
                ]
                self.assertFalse(result["has_syntax_error"])
                self.assertEqual(len(findings), 1)
                position = source.index(marker)
                self.assertEqual(
                    findings[0]["column"],
                    position - source.rfind("\n", 0, position),
                )

    def test_uninitialized_local_reads_are_reported_once_with_exact_location_and_score(self):
        for language, (source, marker, _, _) in UNINITIALIZED_LOCAL_CASES.items():
            with self.subTest(language=language):
                result = analyze_code(language, source)
                findings = [
                    issue for issue in result["issues"]
                    if issue["title"] == "Use of uninitialized variable"
                ]

                self.assertTrue(result["supported"])
                self.assertFalse(result["has_syntax_error"])
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0]["category"], "correctness")
                self.assertEqual(findings[0]["severity"], "error")
                self.assertEqual(findings[0]["source"], "tree_sitter_value_tracking")
                position = source.index(marker) + marker.index("value")
                line_start = source.rfind("\n", 0, position) + 1
                self.assertEqual(
                    findings[0]["line"],
                    source.count("\n", 0, position) + 1,
                )
                self.assertEqual(
                    findings[0]["column"],
                    position - line_start + 1,
                )
                score = calculate_quality_score(
                    source,
                    language,
                    [],
                    findings,
                )
                self.assertEqual(score["score"], 88)
                self.assertEqual(
                    sum("points (" in factor for factor in score["factors"]),
                    1,
                )

    def test_initialized_locals_parameters_and_uncertain_control_flow_are_not_flagged(self):
        for language, (_, _, initialized_source, parameter_source) in UNINITIALIZED_LOCAL_CASES.items():
            for source in (initialized_source, parameter_source):
                with self.subTest(language=language, source=source):
                    result = analyze_code(language, source)
                    self.assertFalse(result["has_syntax_error"])
                    self.assertFalse(any(
                        issue["title"] == "Use of uninitialized variable"
                        for issue in result["issues"]
                    ))

        uncertain = analyze_code(
            "c",
            "int read_value(int flag) {\n"
            "    int value;\n"
            "    if (flag) { value = 5; }\n"
            "    return value;\n"
            "}\n",
        )
        self.assertFalse(uncertain["has_syntax_error"])
        possible_uninitialized = [
            issue for issue in uncertain["issues"]
            if issue["title"] == "Variable may be uninitialized"
        ]
        self.assertEqual(len(possible_uninitialized), 1)

    def test_language_defaults_globals_and_existing_analyzers_are_not_duplicated(self):
        safe_cases = (
            ("go", "package main\nvar shared int\nfunc read() int { var local int; return local + shared }\n"),
            ("c", "int shared; int read_value(void) { return shared; }\n"),
            ("javascript", "function readValue() { let value; return value; }\n"),
            (
                "java",
                "class Reader {\n"
                "    Runnable read() {\n"
                "        int value;\n"
                "        value = 5;\n"
                "        return () -> System.out.println(value);\n"
                "    }\n"
                "}\n",
            ),
        )
        for language, source in safe_cases:
            with self.subTest(language=language):
                result = analyze_code(language, source)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Use of uninitialized variable"
                    for issue in result["issues"]
                ))

        python_result = analyze_code(
            "python",
            "def read_value(flag):\n"
            "    if flag:\n"
            "        value = 5\n"
            "    return value\n",
        )
        python_uninitialized = [
            issue for issue in python_result["issues"]
            if "used-before-assignment" in issue["title"]
        ]
        cpp_result = analyze_code(
            "cpp",
            "int read_value() {\n    int value;\n    return value;\n}\n",
        )
        cpp_uninitialized = [
            issue for issue in cpp_result["issues"]
            if issue["title"] == "Use of uninitialized variable"
        ]
        self.assertEqual(len(python_uninitialized), 1)
        self.assertEqual(len(cpp_uninitialized), 1)

    def test_unused_assignments_are_reported_with_location_and_one_score_penalty(self):
        for language, (overwritten, overwritten_marker, never_used, never_marker, _) in UNUSED_ASSIGNMENT_CASES.items():
            for source, marker in (
                (overwritten, overwritten_marker),
                (never_used, never_marker),
            ):
                with self.subTest(language=language, source=source):
                    result = analyze_code(language, source)
                    findings = [
                        issue for issue in result["issues"]
                        if issue["title"] == "Assigned value is never used"
                    ]

                    self.assertTrue(result["supported"])
                    self.assertFalse(result["has_syntax_error"])
                    self.assertEqual(len(findings), 1)
                    self.assertEqual(findings[0]["category"], "unused")
                    self.assertEqual(findings[0]["severity"], "warning")
                    self.assertEqual(findings[0]["source"], "tree_sitter_value_tracking")
                    position = source.index(marker) + marker.index("value")
                    line_start = source.rfind("\n", 0, position) + 1
                    self.assertEqual(
                        findings[0]["line"],
                        source.count("\n", 0, position) + 1,
                    )
                    self.assertEqual(
                        findings[0]["column"],
                        position - line_start + 1,
                    )
                    score = calculate_quality_score(source, language, [], findings)
                    self.assertEqual(score["score"], 95)
                    self.assertEqual(
                        sum("points (" in factor for factor in score["factors"]),
                        1,
                    )

    def test_used_values_and_uncertain_or_existing_analyzer_cases_are_not_reported(self):
        for language, (_, _, _, _, used) in UNUSED_ASSIGNMENT_CASES.items():
            with self.subTest(language=language):
                result = analyze_code(language, used)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Assigned value is never used"
                    for issue in result["issues"]
                ))

        uncertain_cases = (
            (
                "c",
                "int calculate(int flag) {\n"
                "    int value = 10;\n"
                "    if (flag) value = 20;\n"
                "    return 0;\n"
                "}\n",
            ),
            (
                "c",
                "int calculate(void) {\n"
                "    int value = get_value();\n"
                "    return 0;\n"
                "}\n",
            ),
            (
                "c",
                "int calculate(void) {\n"
                "    int value = 10;\n"
                "    if (value > 0) return 1;\n"
                "    return 0;\n"
                "}\n",
            ),
            (
                "c",
                "void consume(int value);\n"
                "int calculate(void) {\n"
                "    int value = 10;\n"
                "    consume(value);\n"
                "    return 0;\n"
                "}\n",
            ),
            (
                "c",
                "int calculate(int value) {\n"
                "    value = 10;\n"
                "    return 0;\n"
                "}\n",
            ),
            (
                "java",
                "class Sample {\n"
                "    int calculate() {\n"
                "        int value = 10;\n"
                "        Runnable callback = () -> System.out.println(value);\n"
                "        return 0;\n"
                "    }\n"
                "}\n",
            ),
            ("c", "int shared = 10;\nint calculate(void) { return 0; }\n"),
            ("python", "def calculate():\n    value = 10\n    return 0\n"),
            (
                "cpp",
                "int calculate() {\n"
                "    int value = 10;\n"
                "    value = 20;\n"
                "    return value;\n"
                "}\n",
            ),
        )
        for language, source in uncertain_cases:
            with self.subTest(language=language, source=source):
                result = analyze_code(language, source)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Assigned value is never used"
                    for issue in result["issues"]
                ))

        python_findings = [
            issue for issue in analyze_code(
                "python",
                "def calculate():\n    value = 10\n    return 0\n",
            )["issues"]
            if issue["title"].startswith("[W0612]")
        ]
        self.assertEqual(len(python_findings), 1)

    def test_branch_assignments_merge_values_and_initialization_conservatively(self):
        value_merge_languages = {"c", "go", "java"}
        for language in BRANCH_STATE_FORMATS:
            with self.subTest(language=language, scenario="same value"):
                source = _branch_source(
                    language,
                    "value = 0;" if language != "go" else "value = 0",
                    "value = 0;" if language != "go" else "value = 0",
                )
                result = analyze_code(language, source)
                findings = [
                    issue for issue in result["issues"]
                    if issue["title"] == "Division or remainder by variable known to be zero"
                ]
                self.assertFalse(result["has_syntax_error"])
                self.assertEqual(len(findings), int(language in value_merge_languages))
                if findings:
                    position = source.index("10 /")
                    line_start = source.rfind("\n", 0, position) + 1
                    self.assertEqual(findings[0]["line"], source.count("\n", 0, position) + 1)
                    self.assertEqual(findings[0]["column"], position - line_start + 1)
                    score = calculate_quality_score(source, language, [], findings)
                    self.assertEqual(score["score"], 95)
                    self.assertEqual(sum("points (" in factor for factor in score["factors"]), 1)
                self.assertFalse(any(
                    issue["title"] in {
                        "Use of uninitialized variable",
                        "Variable may be uninitialized",
                    }
                    for issue in result["issues"]
                ))

            with self.subTest(language=language, scenario="different values"):
                source = _branch_source(language, "value = 0;", "value = 2;")
                result = analyze_code(language, source)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Division or remainder by variable known to be zero"
                    for issue in result["issues"]
                ))

            with self.subTest(language=language, scenario="one arm initializes"):
                source = _branch_source(language, "value = 0;", None)
                result = analyze_code(language, source)
                findings = [
                    issue for issue in result["issues"]
                    if issue["title"] == "Variable may be uninitialized"
                ]
                self.assertFalse(result["has_syntax_error"])
                if language == "go":
                    self.assertEqual(findings, [])
                    continue
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0]["severity"], "warning")
                self.assertEqual(findings[0]["category"], "correctness")
                position = source.rfind("value")
                line_start = source.rfind("\n", 0, position) + 1
                self.assertEqual(
                    findings[0]["line"],
                    source.count("\n", 0, position) + 1,
                )
                self.assertEqual(
                    findings[0]["column"],
                    position - line_start + 1,
                )
                score = calculate_quality_score(source, language, [], findings)
                self.assertEqual(score["score"], 95)
                self.assertEqual(sum("points (" in factor for factor in score["factors"]), 1)

            with self.subTest(language=language, scenario="early return"):
                source = _branch_source(
                    language,
                    "value = 0;",
                    "return 1;" if language != "kotlin" else "return 1",
                )
                result = analyze_code(language, source)
                findings = [
                    issue for issue in result["issues"]
                    if issue["title"] == "Division or remainder by variable known to be zero"
                ]
                self.assertFalse(result["has_syntax_error"])
                self.assertEqual(len(findings), int(language in value_merge_languages))

    def test_nested_or_unsupported_control_flow_does_not_claim_merged_facts(self):
        source = (
            "int calculate(int first, int second) {\n"
            "    int value;\n"
            "    if (first) {\n"
            "        if (second) value = 0;\n"
            "        else value = 0;\n"
            "    } else {\n"
            "        value = 0;\n"
            "    }\n"
            "    return 10 / value;\n"
            "}\n"
        )
        result = analyze_code("c", source)
        self.assertFalse(result["has_syntax_error"])
        self.assertFalse(any(
            issue["title"] == "Division or remainder by variable known to be zero"
            for issue in result["issues"]
        ))
        unsupported = (
            (
                "c",
                "int calculate(int flag) {\n"
                "    int value;\n"
                "    while (flag) { value = 0; break; }\n"
                "    return 10 / value;\n"
                "}\n",
            ),
            (
                "java",
                "class Sample {\n"
                "    int calculate() {\n"
                "        int value;\n"
                "        try { value = 0; }\n"
                "        catch (RuntimeException error) { value = 0; }\n"
                "        return 10 / value;\n"
                "    }\n"
                "}\n",
            ),
            (
                "c",
                "int calculate(void) {\n"
                "    int value;\n"
                "    if (refresh()) { value = 0; } else { value = 0; }\n"
                "    return 10 / value;\n"
                "}\n",
            ),
        )
        for language, code in unsupported:
            with self.subTest(language=language, source=code):
                result = analyze_code(language, code)
                self.assertFalse(result["has_syntax_error"])
                self.assertFalse(any(
                    issue["title"] == "Division or remainder by variable known to be zero"
                    for issue in result["issues"]
                ))

    def test_constant_if_comparisons_exclude_unreachable_branches(self):
        source = (
            "int calculate(void) {\n"
            "    int value;\n"
            "    if (1 < 2) { return 1; } else { value = 0; }\n"
            "    return 10 / value;\n"
            "}\n"
        )
        result = analyze_code("c", source)
        self.assertFalse(result["has_syntax_error"])
        self.assertTrue(any(
            issue["title"] == "Condition is always true"
            for issue in result["issues"]
        ))
        self.assertFalse(any(
            issue["title"] in {
                "Division or remainder by variable known to be zero",
                "Use of uninitialized variable",
                "Variable may be uninitialized",
            }
            for issue in result["issues"]
        ))


if __name__ == "__main__":
    unittest.main()
