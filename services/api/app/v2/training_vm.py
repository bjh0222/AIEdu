"""Bounded integer interpreter. Source never reaches eval, exec or a host process."""
import ast
import operator
import time

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv, ast.Eq: operator.eq,
       ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.Gt: operator.gt,
       ast.LtE: operator.le, ast.GtE: operator.ge}


class Limit(Exception):
    pass


def require(ok):
    if not ok:
        raise ValueError("不支持的语法或数据")


def parse(code):
    require(isinstance(code, str) and 0 < len(code) <= 4096)
    # Bound parser nesting before AST construction.
    require(sum(c in "+-*/%~([{<>=:" for c in code) <= 256)
    tree = ast.parse(code)
    require(len(list(ast.walk(tree))) <= 512)
    return tree.body


def run(program, args, budget):
    env = dict(args)
    steps = 0
    output = []
    start = time.perf_counter_ns()

    def tick(n=1):
        nonlocal steps
        steps += n
        if steps > budget:
            raise Limit

    def number(x):
        require(type(x) in (int, bool) and abs(x) < 2**63)
        return int(x)

    def value(e):
        tick()
        if isinstance(e, ast.Name):
            return env[e.id]
        if isinstance(e, ast.Constant):
            return number(e.value)
        if isinstance(e, ast.UnaryOp) and isinstance(e.op, (ast.USub, ast.UAdd)):
            return number(value(e.operand)) * (-1 if isinstance(e.op, ast.USub) else 1)
        if isinstance(e, ast.BinOp):
            return number(OPS[type(e.op)](number(value(e.left)), number(value(e.right))))
        if isinstance(e, ast.Compare) and len(e.ops) == 1:
            return OPS[type(e.ops[0])](number(value(e.left)), number(value(e.comparators[0])))
        if isinstance(e, ast.Subscript):
            return value(e.value)[number(value(e.slice))]
        if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and not e.keywords:
            a = [value(x) for x in e.args]
            name = e.func.id
            if name == "range":
                return range(*(number(x) for x in a))
            if name == "abs" and len(a) == 1:
                return abs(number(a[0]))
            if name == "len" and len(a) == 1:
                return len(a[0])
            if name in ("min", "max", "sum"):
                seq = a[0] if len(a) == 1 else a
                tick(len(seq))
                return number({"min": min, "max": max, "sum": sum}[name](map(number, seq)))
        raise ValueError

    def block(body):
        for s in body:
            tick()
            if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
                env[s.targets[0].id] = value(s.value)
            elif isinstance(s, ast.AugAssign) and isinstance(s.target, ast.Name):
                key = s.target.id
                env[key] = number(OPS[type(s.op)](number(env[key]), number(value(s.value))))
            elif isinstance(s, ast.If):
                block(s.body if number(value(s.test)) else s.orelse)
            elif isinstance(s, ast.For) and isinstance(s.target, ast.Name) and not s.orelse:
                for x in value(s.iter):
                    tick()
                    env[s.target.id] = x
                    block(s.body)
            elif isinstance(s, ast.While) and not s.orelse:
                while number(value(s.test)):
                    block(s.body)
            elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and isinstance(s.value.func, ast.Name):
                call = s.value
                require(call.func.id == "print" and not call.keywords and call.args)
                output.extend(number(value(x)) for x in call.args)
                require(len(output) <= 256)
            else:
                raise ValueError

    status = "ok"
    try:
        block(program)
        require(output)
    except Limit:
        status = "limit"
    except (ValueError, TypeError, LookupError, ArithmeticError, RecursionError):
        status = "error"
    return dict(status=status, output=output, steps=steps, us=(time.perf_counter_ns()-start)//1000)
