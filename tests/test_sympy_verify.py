import json
from pathlib import Path
import subprocess
import sys

import pytest

from core.sympy_verify import main


def call(capsys, *arguments, ok=True):
    code = main(arguments)
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is ok, result
    assert code == (0 if ok else 1)
    return result


@pytest.mark.parametrize(("equation", "answer"), [
    ("(x-1)/3+2=4", ["7"]),
    ("(x+4)/5-1=2", ["11"]),
    ("3*(x-2)=2*x+1", ["7"]),
    ("0.2*x+0.1=0.4", ["3/2"]),
    ("-2×x＝6", ["-3"]),
    ("3*x/7+1=8/7", ["1/3"]),
    ("x^2-5*x+6=0", ["2", "3"]),
    ("2*x^2-4*x+2=0", ["1"]),
])
def test_equation_substitutes_into_original(capsys, equation, answer):
    result = call(capsys, "equation", "--eq", equation)
    assert result["solutions"] == answer
    assert [step["residuals"] for step in result["substitution_checks"]] == [["0"]] * len(answer)


@pytest.mark.parametrize(("equation", "status", "nonreal"), [
    ("x+3=x+3", "all", 0),
    ("x+1=x", "none", 0),
    ("x^2+1=0", "none", 2),
])
def test_equation_degenerate_cases(capsys, equation, status, nonreal):
    result = call(capsys, "equation", "--eq", equation)
    assert result["status"] == status
    assert result["nonreal_root_count"] == nonreal


@pytest.mark.parametrize(("equation", "violation"), [
    ("x^2=2", "irrational_root"),
    ("x^2=-1", "nonreal_root"),
    ("x^2=4", "quadratic_equation"),
    ("x=sqrt(2)", "irrational_root"),
])
def test_seventh_grade_blocks_out_of_scope_roots(capsys, equation, violation):
    result = call(capsys, "equation", "--grade", "7", "--eq", equation, ok=False)
    assert result["error"]["code"] == "out_of_scope"
    assert violation in result["error"]["violations"]
    assert "solutions" not in result


@pytest.mark.parametrize(("second_eq", "status"), [
    ("x-y=1", "unique"),
    ("2*x+2*y=10", "infinite"),
    ("2*x+2*y=9", "none"),
])
def test_system_checks_both_equations(capsys, second_eq, status):
    result = call(capsys, "equation", "--vars", "x", "y", "--eq", "x+y=5", "--eq", second_eq)
    assert result["status"] == status
    if status != "none":
        assert result["substitution_checks"][0]["residuals"] == ["0", "0"]
    if status == "unique":
        assert result["solutions"] == [{"x": "3", "y": "2"}]


@pytest.mark.parametrize(("equation", "forbidden", "valid", "extraneous"), [
    ("(x^2-1)/(x-1)=2", ["1"], [], ["1"]),
    ("(x^2-1)/(x-1)=3", ["1"], ["2"], ["1"]),
    ("1/(x-1)=2/(x+1)", ["-1", "1"], ["3"], []),
    ("(x-2)/((x-2)*(x+3))=1", ["-3", "2"], ["-2"], ["2"]),
    ("1/(x-3)=1/(x-3)+1", ["3"], [], ["3"]),
    ("1/((x-1)/(x+1))=3", ["-1", "1"], ["2"], ["-1"]),
    ("x^(-1)=1/2", ["0"], ["2"], []),
])
def test_rational_preserves_original_denominators(capsys, equation, forbidden, valid, extraneous):
    result = call(capsys, "rational", "--eq", equation)
    assert result["forbidden_values"] == forbidden
    assert result["valid_solutions"] == valid
    assert result["extraneous_solutions"] == extraneous
    assert [check["residuals"] for check in result["substitution_checks"]] == [["0"]] * len(valid)


def test_rational_identity_keeps_hole(capsys):
    result = call(capsys, "rational", "--eq", "(x*x-1)/(x-1)=x+1")
    assert result["status"] == "all_in_domain"
    assert result["solution_set"]["notation"] == "(-oo, 1) ∪ (1, oo)"


@pytest.mark.parametrize(("expression_text", "domain", "forbidden"), [
    ("(x^2-1)/(x-1)", "(-oo, 1) ∪ (1, oo)", ["1"]),
    ("sqrt(x-1)/(x-2)", "[1, 2) ∪ (2, oo)", ["2"]),
    ("1/sqrt(x)", "(0, oo)", ["0"]),
    ("sqrt(4-x^2)", "[-2, 2]", []),
    ("sqrt(x)^2", "[0, oo)", []),
    ("sqrt(-x^2)", "{0}", []),
])
def test_rational_real_domain_and_radical_endpoint(capsys, expression_text, domain, forbidden):
    result = call(capsys, "rational", "--expr", expression_text)
    assert result["domain"]["notation"] == domain
    assert result["forbidden_values"] == forbidden


@pytest.mark.parametrize(("comparisons", "interval", "integers"), [
    (("-2*x>4",), "(-oo, -2)", None),
    (("-3*x<=6", "x<1"), "[-2, 1)", [-2, -1, 0]),
    (("0.5<x<=3.5",), "(1/2, 7/2]", [1, 2, 3]),
    (("x>=-1", "x<=-1"), "{-1}", [-1]),
    (("x>=2", "x<2"), "∅", []),
    (("x+1>x", "x<0"), "(-oo, 0)", None),
    (("-2<x<-1",), "(-2, -1)", []),
])
def test_inequality_orientation_endpoints_and_integer_solutions(capsys, comparisons, interval, integers):
    args = ["inequality", *(arg for comparison in comparisons for arg in ("--rel", comparison))]
    result = call(capsys, *args)
    assert result["solution"]["notation"] == interval
    assert result["integer_solutions"] == integers
    if comparisons[0].startswith("-") and "*x" in comparisons[0]:
        assert result["individual"][0]["negative_coefficient"] is True


@pytest.mark.parametrize(("expression_text", "candidate", "equivalent", "complete"), [
    ("x^4-1", "(x^2-1)*(x^2+1)", True, False),
    ("x^4-1", "(x-1)*(x+1)*(x^2+1)", True, True),
    ("2*x^2+2*x", "x*(2*x+2)", True, False),
    ("2*x^2+2*x", "2*x*(x+1)", True, True),
    ("x^2-1", "(x-1)*(x+2)", False, True),
    ("x^2+2*x+1", "(x+1)^2", True, True),
    ("x^2-y^2", "(x+y)*(x-y)", True, True),
])
def test_factor_equivalence_and_completeness(capsys, expression_text, candidate, equivalent, complete):
    result = call(capsys, "factor", "--vars", "x", "y", "--expr", expression_text,
                  "--candidate", candidate, ok=equivalent and complete)
    assert result["equivalent"] is equivalent
    assert result["fully_factored"] is complete


@pytest.mark.parametrize(("expression_text", "interval", "minimum", "maximum"), [
    ("(x-2)^2-3", "0,4", ("-3", ["2"]), ("1", ["0", "4"])),
    ("-(x-2)^2+3", "0,1", ("-1", ["0"]), ("2", ["1"])),
    ("x^2", "0,0", ("0", ["0"]), ("0", ["0"])),
    ("x^2+1", "-1/2,1", ("1", ["0"]), ("2", ["1"])),
    ("2*x^2-8*x+6", "2,3", ("-2", ["2"]), ("0", ["3"])),
])
def test_quadratic_closed_interval_extrema(capsys, expression_text, interval, minimum, maximum):
    result = call(capsys, "quadratic", "--expr", expression_text, f"--interval={interval}")
    assert result["extrema"]["min"] == {"value": minimum[0], "at": minimum[1]}
    assert result["extrema"]["max"] == {"value": maximum[0], "at": maximum[1]}


def test_quadratic_geometry(capsys):
    result = call(capsys, "quadratic", "--expr", "2*x^2-8*x+6")
    assert result["axis"] == {"x": "2"}
    assert result["vertex"] == ["2", "-2"]
    assert result["opening"] == "up"
    assert result["intercepts"] == {"x": [["1", "0"], ["3", "0"]], "y": ["0", "6"]}


@pytest.mark.parametrize("args", [
    ("equation", "--eq", "1/0=0"),
    ("equation", "--eq", "x/x=1"),
    ("equation", "--eq", "x+sqrt(-1)^2=0"),
    ("equation", "--eq", "sin(x)=0"),
    ("equation", "--eq", "x**(2**8)=0"),
    ("rational", "--grade", "7", "--eq", "1/x=1"),
    ("rational", "--grade", "8", "--eq", "1/x=x"),
    ("inequality", "--rel", "sqrt(x)^2>=0"),
    ("inequality", "--rel", "x^2<2"),
    ("quadratic", "--expr", "x^2", "--interval=2,1"),
    ("quadratic", "--grade", "8", "--expr", "x^2"),
])
def test_invalid_or_out_of_scope_is_structured(capsys, args):
    result = call(capsys, *args, ok=False)
    assert result["error"]["message"]


def test_real_cli_uses_json_and_exit_status():
    path = Path(__file__).resolve().parents[1] / "core/sympy_verify.py"
    result = subprocess.run([sys.executable, str(path), "rational", "--eq", "(x-2)/(x-2)=2"],
                            capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["valid_solutions"] == []
