"""以精确代数验算初中变式题。参数和结果格式见 SPEC.md。"""

import argparse
import ast
from dataclasses import dataclass, field
import json
import operator
import re
import sys

import sympy as sp


@dataclass
class OriginalDomain:
    denominators: list = field(default_factory=list)
    radicands: list = field(default_factory=list)


class VerificationError(ValueError):
    def __init__(self, message, code="invalid_input", **details):
        super().__init__(message)
        self.code = code
        self.details = details


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}
COMPARISONS = {ast.Lt: sp.Lt, ast.LtE: sp.Le, ast.Gt: sp.Gt, ast.GtE: sp.Ge}
TRANSLATION = str.maketrans({"×": "*", "÷": "/", "−": "-", "≤": "<=", "≥": ">=",
                             "＝": "=", "（": "(", "）": ")", "^": "**"})


def grammar(text):
    text = text.translate(TRANSLATION).strip()
    if len(text) > 256:
        raise VerificationError("单条算式最多 256 个字符")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as error:
        raise VerificationError("请用括号和明确的乘号书写算式") from error
    if sum(1 for _ in ast.walk(tree)) > 100:
        raise VerificationError("算式过长，请拆分")
    return tree.body, text


def evaluate(node, text, symbols, original):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        literal = ast.get_source_segment(text, node)
        if not re.fullmatch(r"(?:[0-9]{1,12}(?:\.[0-9]{0,12})?|\.[0-9]{1,12})", literal):
            raise VerificationError("数字请用整数、普通小数或分数")
        return sp.Rational(literal)
    if isinstance(node, ast.Name) and node.id in symbols:
        return symbols[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = evaluate(node.operand, text, symbols, original)
        return -value if isinstance(node.op, ast.USub) else value
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "sqrt"
            and len(node.args) == 1 and not node.keywords):
        value = evaluate(node.args[0], text, symbols, original)
        if value.is_real is False or value.is_nonnegative is False:
            raise VerificationError("平方根的被开方数必须允许非负实数")
        original.radicands.append(value)
        return sp.sqrt(value)
    if not isinstance(node, ast.BinOp):
        raise VerificationError("仅接受已声明变量、四则运算、整数次幂和 sqrt")
    left = evaluate(node.left, text, symbols, original)
    if isinstance(node.op, ast.Pow):
        exponent = ast.get_source_segment(text, node.right).replace(" ", "")
        if not re.fullmatch(r"[+-]?[0-8]", exponent):
            raise VerificationError("指数须是 −8 到 8 之间的整数")
        power = int(exponent)
        if power < 0:
            register_denominator(left, original)
        return left ** power
    right = evaluate(node.right, text, symbols, original)
    if isinstance(node.op, ast.Div):
        register_denominator(right, original)
        return left / right
    operation = OPS.get(type(node.op))
    if operation is None:
        raise VerificationError("不支持该运算")
    return operation(left, right)


def register_denominator(value, original):
    if value.is_zero:
        raise VerificationError("原式有恒为零的分母")
    original.denominators.append(value)


def expression(text, symbols, original):
    node, text = grammar(text)
    return evaluate(node, text, symbols, original)


def equality(text, symbols, original):
    parts = text.translate(TRANSLATION).split("=")
    if len(parts) != 2:
        raise VerificationError("每条方程须有一个等号")
    return tuple(expression(part, symbols, original) for part in parts)


def polynomial(value, variables):
    result = sp.Poly(value, *variables)
    if any(coefficient.is_real is not True or coefficient.is_finite is not True
           for coefficient in result.coeffs()):
        raise VerificationError("系数必须是有限实数")
    return result


def require_polynomial_domain(original):
    if any(part.free_symbols for part in original.denominators):
        raise VerificationError("含未知数的原分母请用 rational 模式")
    if any(value.free_symbols for value in original.radicands):
        raise VerificationError("含未知数的根式定义域请用 rational --expr")


def disallow_before(grade, minimum, label, **details):
    if grade is not None and grade < minimum:
        raise VerificationError(f"当前年级跳过{label}，请选孩子已学的题", "out_of_scope", **details)


def symbolic_order(values):
    return sorted(values, key=lambda value: sp.default_sort_key(value))


def strings(values):
    return [sp.sstr(value) for value in values]


def checked_substitution(equations, assignment):
    residuals = [sp.simplify((left - right).subs(assignment, simultaneous=True)) for left, right in equations]
    if any(value.is_zero is not True for value in residuals):
        raise VerificationError("候选解代回原式未通过", "substitution_failed")
    return {"values": {str(key): str(value) for key, value in assignment.items()}, "residuals": strings(residuals)}


def finite_roots(poly, variable, domain):
    roots = sp.solveset(poly.as_expr(), variable, domain=domain)
    if roots == sp.S.EmptySet:
        return []
    if not isinstance(roots, sp.FiniteSet):
        raise VerificationError("求解未得到可验证的有限根", "unsolved")
    return symbolic_order(roots)


def verify_equation(args, symbols):
    original = OriginalDomain()
    variables = tuple(symbols.values())
    equations = [equality(text, symbols, original) for text in args.eq]
    require_polynomial_domain(original)
    if len(equations) != len(variables):
        raise VerificationError("一元写一条方程，二元一次方程组写两条")
    polys = [polynomial(left - right, variables) for left, right in equations]
    degrees = [polynomial(side, variables).total_degree() for pair in equations for side in pair]
    if len(variables) == 2:
        if max(degrees) > 1:
            raise VerificationError("二元方程组须为一次")
        solutions = list(sp.linsolve([poly.as_expr() for poly in polys], variables))
        if not solutions:
            return {"kind": "system", "status": "none", "solutions": [], "substitution_checks": []}
        assignment = dict(zip(variables, solutions[0]))
        parameters = set().union(*(value.free_symbols for value in assignment.values()))
        if args.grade == 7 and any(value.is_rational is False for value in assignment.values() if not value.free_symbols):
            raise VerificationError("七年级方程组的解须为有理数", "out_of_scope", violations=["irrational_root"])
        checked = checked_substitution(equations, assignment)
        return {"kind": "system", "status": "infinite" if parameters else "unique",
                "solutions": [checked["values"]], "parameters": strings(symbolic_order(parameters)),
                "substitution_checks": [checked]}
    variable = variables[0]
    poly = polys[0]
    degree = max(degrees)
    if degree > 2:
        raise VerificationError("只支持一元一次和一元二次方程")
    if poly.is_zero:
        roots, nonreal = [], []
    else:
        complex_roots = finite_roots(poly, variable, sp.S.Complexes)
        roots = [root for root in complex_roots if root.is_real is True]
        nonreal = [root for root in complex_roots if root.is_real is False]
        if len(roots) + len(nonreal) != len(complex_roots):
            raise VerificationError("无法确定根是否为实数", "unsolved")
    violations = []
    if args.grade == 7:
        if any(root.is_rational is not True for root in roots):
            violations.append("irrational_root")
        if nonreal:
            violations.append("nonreal_root")
    if degree == 2:
        disallow_before(args.grade, 9, "一元二次方程", violations=["quadratic_equation", *violations])
    if violations:
        raise VerificationError("七年级练习的根须是有理数", "out_of_scope", violations=violations)
    checks = [checked_substitution(equations, {variable: root}) for root in roots]
    status = "all" if poly.is_zero else "finite" if roots else "none"
    return {"kind": "quadratic" if degree == 2 else "linear", "status": status,
            "solutions": strings(roots), "solution_set": "R" if status == "all" else None,
            "nonreal_root_count": len(nonreal), "substitution_checks": checks}


def set_parts(solution):
    if solution == sp.S.EmptySet:
        return []
    if solution == sp.S.Reals:
        return [sp.Interval(-sp.oo, sp.oo)]
    return list(solution.args) if isinstance(solution, sp.Union) else [solution]


def describe_set(solution):
    intervals, points, notation = [], [], []
    for part in set_parts(solution):
        if isinstance(part, sp.Interval):
            left, right = str(part.start), str(part.end)
            intervals.append({"left": left, "right": right,
                              "left_closed": not part.left_open, "right_closed": not part.right_open})
            notation.append(f"{'(' if part.left_open else '['}{left}, {right}{')' if part.right_open else ']'}")
        elif isinstance(part, sp.FiniteSet):
            points.extend(strings(part))
            notation.append("{" + ", ".join(strings(part)) + "}")
        else:
            raise VerificationError("暂时无法用区间或点完整表示结果", "unsolved")
    return {"notation": " ∪ ".join(notation) or "∅", "intervals": intervals, "points": points}


def truth_set(relation, variable):
    if relation == sp.S.true:
        return sp.S.Reals
    if relation == sp.S.false:
        return sp.S.EmptySet
    return sp.solve_univariate_inequality(relation, variable, relational=False)


def original_domain(original, variable):
    forbidden = sp.S.EmptySet
    for divisor in original.denominators:
        forbidden = forbidden.union(sp.solveset(divisor, variable, domain=sp.S.Reals))
    domain = sp.S.Reals - forbidden
    for radicand in original.radicands:
        domain = domain.intersect(truth_set(sp.Ge(radicand, 0), variable))
    return domain, forbidden


def clear_fractions(left, right, original, variable):
    # 原分母仍参与最小公分母，约掉的因式也能标记为候选增根。
    denominators = [sp.cancel(side).as_numer_denom()[1] for side in (left, right)]
    denominators.extend(sp.cancel(divisor).as_numer_denom()[0] for divisor in original.denominators)
    common = sp.Poly(1, variable, domain=sp.QQ)
    for denominator in denominators:
        common = sp.lcm(common, sp.Poly(denominator, variable, domain=sp.QQ))
    return sp.Poly(sp.cancel((left - right) * common.as_expr()), variable, domain=sp.QQ)


def verify_rational(args, symbols):
    variable, = symbols.values()
    original = OriginalDomain()
    if args.eq:
        sides = equality(args.eq, symbols, original)
        if original.radicands:
            raise VerificationError("分式方程仅支持有理式，含根式的定义域请用 --expr")
    else:
        value = expression(args.expr, symbols, original)
    if original.denominators and any(part.free_symbols for part in original.denominators):
        disallow_before(args.grade, 8, "分式")
    domain, forbidden = original_domain(original, variable)
    result = {"domain": describe_set(domain), "forbidden_values": describe_set(forbidden)["points"]}
    if not args.eq:
        if domain == sp.S.EmptySet:
            raise VerificationError("原式在实数范围没有定义")
        return {**result, "simplified": str(sp.cancel(value))}
    reduced = sp.Poly(sp.cancel(sides[0] - sides[1]).as_numer_denom()[0], variable)
    if reduced.degree() > 1:
        disallow_before(args.grade, 9, "化简后仍需解的高次方程")
    poly = clear_fractions(*sides, original, variable)
    if poly.is_zero:
        return {**result, "cleared_equation": "0 = 0", "solution_set": describe_set(domain),
                "valid_solutions": [], "extraneous_solutions": [], "substitution_checks": [],
                "status": "all_in_domain"}
    candidates = finite_roots(poly, variable, sp.S.Reals)
    valid = [root for root in candidates if domain.contains(root) == sp.S.true]
    extraneous = [root for root in candidates if domain.contains(root) == sp.S.false]
    if len(valid) + len(extraneous) != len(candidates):
        raise VerificationError("无法验证候选解是否在原定义域", "unsolved")
    return {**result, "cleared_equation": f"{poly.as_expr()} = 0", "valid_solutions": strings(valid),
            "extraneous_solutions": strings(extraneous), "status": "finite" if valid else "none",
            "solution_set": describe_set(sp.FiniteSet(*valid)),
            "substitution_checks": [checked_substitution([sides], {variable: root}) for root in valid]}


def integer_points(solution):
    ranges = []
    for part in set_parts(solution):
        if isinstance(part, sp.FiniteSet):
            ranges.extend((int(point), int(point)) for point in part if point.is_integer is True)
            continue
        if part.start == -sp.oo or part.end == sp.oo:
            return None, None
        low = sp.floor(part.start) + 1 if part.left_open else sp.ceiling(part.start)
        high = sp.ceiling(part.end) - 1 if part.right_open else sp.floor(part.end)
        ranges.append((int(low), int(high)))
    count = sum(max(0, high - low + 1) for low, high in ranges)
    values = sorted(value for low, high in ranges for value in range(low, high + 1)) if count <= 2000 else None
    return values, count


def verify_inequality(args, symbols):
    variable, = symbols.values()
    result = sp.S.Reals
    steps = []
    for expr in args.rel:
        tree, text = grammar(expr)
        if not isinstance(tree, ast.Compare) or not all(type(op) in COMPARISONS for op in tree.ops):
            raise VerificationError("不等式用 <、<=、> 或 >=，每次 --rel 写一条或一个连式")
        original = OriginalDomain()
        values = [evaluate(node, text, symbols, original) for node in (tree.left, *tree.comparators)]
        require_polynomial_domain(original)
        if any(polynomial(value, (variable,)).degree() > 1 for value in values):
            raise VerificationError("只支持一元一次不等式")
        for op, left, right in zip(tree.ops, values, values[1:]):
            poly = polynomial(left - right, (variable,))
            step = truth_set(COMPARISONS[type(op)](left, right), variable)
            steps.append({"negative_coefficient": poly.nth(1).is_negative is True, "solution": describe_set(step)})
            result = result.intersect(step)
    values, count = integer_points(result)
    return {"solution": describe_set(result), "integer_solutions": values,
            "integer_count": count, "individual": steps}


def verify_factor(args, symbols):
    disallow_before(args.grade, 8, "因式分解")
    variables = tuple(symbols.values())
    original = OriginalDomain()
    value = expression(args.expr, symbols, original)
    candidate = expression(args.candidate, symbols, original)
    require_polynomial_domain(original)
    expanded = sp.Poly(value, *variables, domain=sp.QQ)
    proposed = sp.Poly(candidate, *variables, domain=sp.QQ)
    if expanded.total_degree() < 1:
        raise VerificationError("请选择一个可检查因式结构的非恒定多项式")
    equivalent = expanded == proposed
    unresolved = []
    for factor in sp.Mul.make_args(candidate):
        base, _ = factor.as_base_exp()
        if not base.free_symbols:
            continue
        content, factors = sp.factor_list(base, *variables)
        if abs(content) != 1 or len(factors) != 1 or factors[0][1] != 1:
            unresolved.append(str(base))
    complete = not unresolved and proposed.total_degree() > 0
    return {"ok": equivalent and complete, "equivalent": equivalent, "fully_factored": complete,
            "remaining_factors": unresolved, "factorization": str(sp.factor(value))}


def verify_quadratic(args, symbols):
    disallow_before(args.grade, 9, "二次函数")
    variable, = symbols.values()
    original = OriginalDomain()
    poly = polynomial(expression(args.expr, symbols, original), (variable,))
    require_polynomial_domain(original)
    if poly.degree() != 2:
        raise VerificationError("二次项系数须非零")
    a, b, c = poly.all_coeffs()
    h = -b / (2 * a)
    k = poly.eval(h)
    roots = finite_roots(poly, variable, sp.S.Reals)
    result = {"axis": {str(variable): str(h)}, "vertex": strings((h, k)),
              "opening": "up" if a.is_positive else "down",
              "intercepts": {"x": [strings((root, 0)) for root in roots], "y": strings((0, c))}}
    if args.interval:
        endpoints = args.interval.split(",")
        if len(endpoints) != 2:
            raise VerificationError("闭区间请写为 --interval=左端点,右端点")
        left, right = [expression(text, {}, OriginalDomain()) for text in endpoints]
        if any(bound.is_real is not True or bound.is_finite is not True for bound in (left, right)) or left > right:
            raise VerificationError("闭区间需要两个顺序正确的有限实数端点")
        candidates = sorted({left, right, *([h] if left <= h <= right else [])})
        table = [(point, poly.eval(point)) for point in candidates]
        bounds = {"min": min(value for _, value in table), "max": max(value for _, value in table)}
        result["closed_interval"] = strings((left, right))
        result["extrema"] = {kind: {"value": str(value), "at": strings(point for point, y in table if y == value)}
                             for kind, value in bounds.items()}
    return result


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise VerificationError(message)


def build_parser():
    parser = JsonParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode, handler in (("equation", verify_equation), ("rational", verify_rational),
                          ("inequality", verify_inequality), ("factor", verify_factor), ("quadratic", verify_quadratic)):
        command = commands.add_parser(mode)
        command.set_defaults(handler=handler)
        command.add_argument("--grade", type=int, choices=(7, 8, 9))
        if mode in ("equation", "factor"):
            command.add_argument("--vars", nargs="+", default=["x"])
        else:
            command.add_argument("--var", dest="vars", action="append")
        if mode == "equation":
            command.add_argument("--eq", action="append", required=True)
        elif mode == "rational":
            inputs = command.add_mutually_exclusive_group(required=True)
            inputs.add_argument("--expr")
            inputs.add_argument("--eq")
        elif mode == "inequality":
            command.add_argument("--rel", action="append", required=True)
        else:
            command.add_argument("--expr", required=True)
            if mode == "factor":
                command.add_argument("--candidate", required=True)
            else:
                command.add_argument("--interval")
    return parser


def signed_arguments(argv):
    # 让以负号开头的算式直接跟在参数后，如 --rel '-2*x>4'。
    expressions = {"--eq", "--expr", "--rel", "--candidate", "--interval"}
    pending = iter(argv)
    for token in pending:
        if token not in expressions:
            yield token
            continue
        following = next(pending, None)
        if following and following.startswith("-") and not following.startswith("--") and following != "-h":
            yield f"{token}={following}"
        else:
            yield token
            if following is not None:
                yield following


def main(argv=None):
    mode = None
    try:
        args = build_parser().parse_args(list(signed_arguments(sys.argv[1:] if argv is None else argv)))
        mode = args.mode
        names = args.vars or ["x"]
        count = 2 if mode in ("equation", "factor") else 1
        if (not 1 <= len(names) <= count or len(set(names)) != len(names)
                or any(not re.fullmatch(r"[a-z]", name) for name in names)):
            raise VerificationError("请声明一或两个不同的小写变量，例如 x 或 x y")
        symbols = {name: sp.Symbol(name, real=True) for name in names}
        output = {"ok": True, "mode": mode, **args.handler(args, symbols)}
    except VerificationError as error:
        output = {"ok": False, "mode": mode, "error": {"code": error.code, "message": str(error), **error.details}}
    except (NotImplementedError, TypeError, ValueError, sp.PolynomialError, ZeroDivisionError) as error:
        output = {"ok": False, "mode": mode, "error": {"code": "unsolved", "message": str(error)}}
    print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    return int(not output["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
