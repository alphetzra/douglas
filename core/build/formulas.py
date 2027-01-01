"""Small evaluator for common Excel formulas."""
import calendar, re
from datetime import date, timedelta
E0 = date(1899, 12, 30)
SH = r"(?:(?:'[^']+'|[A-Za-z_][\w]*)!)?"
TOK = re.compile(r'\s*(?:(?P<s>"(?:[^"]|"")*")|(?P<r>' + SH + r'(?:\$?[A-Z]{1,2}\$?\d+(?::\$?[A-Z]{1,2}\$?\d+)?|\$?[A-Z]{1,2}:\$?[A-Z]{1,2}))(?![A-Za-z(\d])|(?P<n>\d*\.?\d+)|(?P<b>TRUE|FALSE)(?!\()|(?P<f>[A-Z]+)(?=\()|(?P<o><>|>=|<=|[-+*/^&=<>(),%]))\s*')
class Grid(list): w = 1      # a range that remembers how many columns it has
class XlError(Exception): pass
class Unsupported(Exception): pass
c2n = lambda c: sum((ord(x) - 64) * 26**i for i, x in enumerate(reversed(c)))
def n2c(n):
    s = ""
    while n: n, r = divmod(n - 1, 26); s = chr(65 + r) + s
    return s
def num(v):
    if v is None: return 0
    if isinstance(v, (int, float)): return v
    m = re.fullmatch(r"\s*(\d+):(\d\d)(?::(\d\d))?\s*", v)
    if m: return (int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0)) / 86400
    try: return float(v)
    except ValueError: pass
    try: return (date.fromisoformat(v) - E0).days
    except ValueError: raise XlError("#VALUE!")
ONE = frozenset("LEFT RIGHT MID LEN SUBSTITUTE YEAR MONTH DAY DATE TIME TEXT VALUE DATEVALUE TIMEVALUE HOUR MINUTE LOWER UPPER TRIM ABS INT MOD ROUND ROUNDUP ROUNDDOWN ISNUMBER ISBLANK ISTEXT EOMONTH FIND SEARCH NOT".split())
class Calc:
    def __init__(s, d): s.d = d; s.m = {}; s.b = set(); s.notes = []
    def get(s, sh, ref):
        k = (sh, ref)
        if k in s.m:
            if isinstance(s.m[k], XlError): raise s.m[k]
            return s.m[k]
        if sh not in s.d: raise XlError("#REF!")
        v = s.d[sh].get(ref)
        if isinstance(v, str) and v.startswith("="):
            if k in s.b: raise XlError("circular")
            s.b.add(k)
            try: v = s.run(sh, v[1:]); v = 0 if v is None else v
            except (TypeError, IndexError, AttributeError) as e: raise Unsupported(f"{sh}!{ref}: {e}")
            except ZeroDivisionError: s.m[k] = XlError("#DIV/0!"); raise s.m[k]
            except XlError as e: s.m[k] = e; raise
        s.m[k] = v; return v
    def rng(s, sh, t):
        if "!" in t: sh, t = t.rsplit("!", 1); sh = sh.strip("'")
        a = t.replace("$", "").split(":")
        if len(a) == 1: return s.get(sh, a[0])
        if not a[0][-1].isdigit():   # whole columns, down to the last used row
            if sh not in s.d: raise XlError("#REF!")
            last = max((int(re.sub(r"\D", "", k)) for k in s.d[sh]), default=1); a = [a[0] + "1", a[1] + str(last)]
        (c1, r1), (c2, r2) = [re.match(r"([A-Z]+)(\d+)", x).groups() for x in a]
        g = Grid(s.get(sh, f"{n2c(c)}{r}") for r in range(int(r1), int(r2) + 1) for c in range(c2n(c1), c2n(c2) + 1)); g.w = c2n(c2) - c2n(c1) + 1
        return g
    def run(s, sh, f):
        f = re.sub(r"((?:'[^']+'|[A-Za-z_]\w*)!)(\$?[A-Z]{1,2}\$?\d+):\1", r"\1\2:", f)   # Sheet!A1:Sheet!B2
        t = []; p = 0
        while p < len(f):
            m = TOK.match(f, p)
            if not m or m.end() == p: raise Unsupported(f)
            t.append((m.lastgroup, m[m.lastgroup])); p = m.end()
        t.append(("end", "")); i = [0]
        pk = lambda: t[i[0]][1] if t[i[0]][0] == "o" else None
        def nx(): i[0] += 1; return t[i[0] - 1]
        def el(a, b, g):
            if isinstance(a, list) or isinstance(b, list):
                n = len(a) if isinstance(a, list) else len(b)
                return [g(x, y) for x, y in zip(a if isinstance(a, list) else [a] * n, b if isinstance(b, list) else [b] * n)]
            return g(a, b)
        def level(ops, sub, g):
            def h():
                a = sub()
                while pk() in ops: o = nx()[1]; a = el(a, sub(), lambda x, y: g(x, o, y))
                return a
            return h
        ar = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": lambda a, b: a / b, "^": lambda a, b: a**b}
        ma = lambda x, o, y: ar[o](num(x), num(y))
        def neg():
            if pk() in ("-", "+"):
                o = nx()[1]; v = neg(); return el(v, 0, lambda x, _: -num(x)) if o == "-" else v
            v = atom()
            while pk() == "%": nx(); v = num(v) / 100
            return v
        def expr(): return cmp_()
        def skip():
            d = 0
            while True:
                k, x = t[i[0]]
                if k == "end": raise Unsupported(f)
                if d == 0 and k == "o" and x in (",", ")"): return
                d += (k, x) == ("o", "("); d -= (k, x) == ("o", ")"); i[0] += 1
        def atom():
            k, v = nx()
            if k == "s": return v[1:-1].replace('""', '"')
            if k == "n": return float(v) if "." in v else int(v)
            if k == "b": return v == "TRUE"
            if k == "r": return s.rng(sh, v)
            if v == "(":
                x = expr()
                if nx()[1] != ")": raise Unsupported(f)
                return x
            if k != "f": raise Unsupported(f)
            nx()
            if v in ("IF", "IFERROR"):
                pos = []
                while True:
                    pos.append(i[0]); skip()
                    if nx()[1] == ")": break
                end = i[0]
                def at(q): i[0] = pos[q]; return expr()
                if v == "IF": x = at(1) if at(0) else (at(2) if len(pos) > 2 else False)
                else:
                    try: x = at(0)
                    except (XlError, ZeroDivisionError): x = at(1)
                i[0] = end; return x
            a = []
            if pk() != ")":
                a.append(expr())
                while pk() == ",": nx(); a.append(expr())
            if nx()[1] != ")": raise Unsupported(f)
            return s.fn(v, a)
        pw = level(("^",), neg, ma); mul = level(("*", "/"), pw, ma); add = level(("+", "-"), mul, ma)
        cat = level(("&",), add, lambda x, o, y: s.txt(x) + s.txt(y)); cmp_ = level(("=", "<>", "<", ">", "<=", ">="), cat, lambda x, o, y: s.cmp(x, o, y))
        x = expr()
        if t[i[0]][0] != "end": raise Unsupported(f)
        return x
    def txt(s, v): return "" if v is None else str(v)
    def cmp(s, a, o, b):
        if a is None: a = "" if isinstance(b, str) else 0
        if b is None: b = "" if isinstance(a, str) else 0
        key = lambda v: (1, v.lower()) if isinstance(v, str) else (0, v)
        a, b = key(a), key(b); return {"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[o]
    def ok(s, v, c):
        m = re.match(r"(<=|>=|<>|<|>|=)(.*)", c) if isinstance(c, str) else None
        o, c = (m[1], m[2]) if m else ("=", c)
        try: c = float(c)
        except (TypeError, ValueError): pass
        if o in ("=", "<>"): return s.cmp(v, o, c) if v is not None else o == "<>"
        return isinstance(v, (int, float)) == isinstance(c, float) and v is not None and s.cmp(v, o, c)
    def fn(s, n, a):
        # Functions that work on one value go through a whole range value by value, as in Excel.
        if n in ONE and any(isinstance(x, list) for x in a):
            k = max(len(x) for x in a if isinstance(x, list))
            return [s.fn(n, [x[i] if isinstance(x, list) else x for x in a]) for i in range(k)]
        isn = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
        def nums(xs): return [v for x in xs for v in (x if isinstance(x, list) else [num(x)]) if isn(v)]
        li = lambda x: x if isinstance(x, list) else [x]
        def hits(p):
            for j in range(0, len(p), 2):   # a filter that misses what is really in the data
                c = p[j + 1]
                if isinstance(c, str) and not re.match(r"[<>]=?-?[\d.]|[<>]$", c):
                    w = re.sub(r"^(<>|=)", "", c); vals = [v for v in li(p[j]) if isinstance(v, str)]; same = [v for v in vals if v.lower() == w.lower()]
                    near = sorted({v for v in vals if v.strip().lower() == w.strip().lower() and v.lower() != w.lower()})
                    if near: s.notes.append(f"the filter {w!r} does not count {near}")
                    if c.startswith("<>") and w and not same: s.notes.append(f"the filter {c!r} looks for a value that never occurs; the data has {sorted(set(vals))[:8]}")
            return [all(s.ok(li(p[j])[k], p[j + 1]) for j in range(0, len(p), 2)) for k in range(len(li(p[0])))]
        if n == "SUM": return sum(nums(a))
        if n == "MAX": return max(nums(a), default=0)
        if n == "MIN": return min(nums(a), default=0)
        if n == "AVERAGE": v = nums(a); return sum(v) / len(v)
        if n == "COUNT": return len(nums(a))
        if n == "COUNTA": return sum(v is not None for x in a for v in li(x))
        if n == "ROUND": q = 10 ** int(num(a[1])); v = num(a[0]) * q; return (int(abs(v) + 0.5 + 1e-9) * (1 if v >= 0 else -1)) / q
        if n == "ABS": return abs(num(a[0]))
        if n == "MOD": return num(a[0]) % num(a[1])
        if n == "INT": return num(a[0]) // 1
        if n in ("COUNTIF", "COUNTIFS"): return sum(hits(a))
        if n == "SUMIF": return sum(v for v, h in zip(li(a[2] if len(a) > 2 else a[0]), hits(a[:2])) if h and isn(v))
        if n == "SUMIFS": return sum(v for v, h in zip(li(a[0]), hits(a[1:])) if h and isn(v))
        if n == "AVERAGEIFS": v = [v for v, h in zip(li(a[0]), hits(a[1:])) if h and isn(v)]; return sum(v) / len(v)
        if n in ("LARGE", "SMALL"):
            v = sorted(nums(a[:1]), reverse=n == "LARGE"); k = int(num(a[1]))
            if not 1 <= k <= len(v): raise XlError("#NUM!")
            return v[k - 1]
        if n == "MEDIAN": v = sorted(nums(a)); return (v[(len(v) - 1) // 2] + v[len(v) // 2]) / 2
        if n == "SUMPRODUCT":
            out = 0
            for row in zip(*map(li, a)):
                p = 1
                for v in row: p *= v if isn(v) or (len(a) == 1 and isinstance(v, bool)) else 0
                out += p
            return out
        if n == "AND": return all(v for x in a for v in li(x))
        if n == "OR": return any(v for x in a for v in li(x))
        if n == "NOT": return not a[0]
        if n in ("TIMEVALUE", "DATEVALUE", "VALUE"): return num(a[0])
        if n == "HOUR": return int(num(a[0]) * 24 + 1e-9) % 24
        if n == "MINUTE": return round(num(a[0]) * 1440) % 60
        if n in ("LOWER", "UPPER", "TRIM"): return {"LOWER": str.lower, "UPPER": str.upper, "TRIM": str.strip}[n](s.txt(a[0]))
        d = lambda v: E0 + timedelta(int(num(v)))
        T = s.txt; I = lambda i, z=1: int(num(a[i])) if len(a) > i else z
        if n == "LEFT": return T(a[0])[:I(1)]
        if n == "RIGHT": return T(a[0])[-I(1):] if I(1) else ""
        if n == "MID": return T(a[0])[I(1) - 1:I(1) - 1 + I(2)]
        if n == "LEN": return len(T(a[0]))
        if n in ("FIND", "SEARCH"):
            x, y = T(a[0]), T(a[1]); k = (y if n == "FIND" else y.lower()).find(x if n == "FIND" else x.lower(), I(2) - 1)
            if k < 0: raise XlError("#VALUE!")
            return k + 1
        if n == "SUBSTITUTE": return T(a[0]).replace(T(a[1]), T(a[2]))
        if n in ("CONCATENATE", "CONCAT"): return "".join(T(v) for x in a for v in li(x))
        if n == "YEAR": return [d(v).year if v not in (None, "") else 1900 for v in a[0]] if isinstance(a[0], list) else d(a[0]).year
        if n == "MONTH": return [d(v).month if v not in (None, "") else 1 for v in a[0]] if isinstance(a[0], list) else d(a[0]).month
        if n == "DAY": return d(a[0]).day
        if n == "DATE": y, m = divmod(I(1) - 1, 12); return (date(I(0) + y, m + 1, 1) - E0).days + I(2) - 1
        if n == "TIME": return (I(0) * 3600 + I(1) * 60 + I(2)) / 86400
        if n == "EOMONTH": x = d(a[0]); y, m = divmod(x.year * 12 + x.month + I(1), 12); return (date(y, m + 1, 1) - E0).days - 1
        if n in ("ISNUMBER", "ISBLANK", "ISTEXT"): v = a[0]; return isn(v) if n == "ISNUMBER" else v is None if n == "ISBLANK" else isinstance(v, str)
        if n in ("ROUNDUP", "ROUNDDOWN"): import math; q = 10 ** I(1, 0); v = abs(num(a[0])) * q; return (math.ceil(v - 1e-9) if n == "ROUNDUP" else math.floor(v + 1e-9)) / q * (1 if num(a[0]) >= 0 else -1)
        if n == "AVERAGEIF": v = [x for x, h in zip(li(a[2] if len(a) > 2 else a[0]), hits(a[:2])) if h and isn(x)]; return sum(v) / len(v)
        def day(v, fmt):
            if isinstance(v, str) and not re.search(r"\d", v): return v
            z = d(v); names = calendar.month_name[z.month]; o = {"yyyy": f"{z.year}", "yy": f"{z.year % 100:02}", "mmmm": names, "mmm": names[:3], "mm": f"{z.month:02}", "m": str(z.month), "dd": f"{z.day:02}", "d": str(z.day)}
            if not re.search(r"[ymd]", fmt.lower()): raise Unsupported("TEXT with " + fmt)
            return re.sub(r"y{4}|yy|m{3,4}|mm|m|dd|d", lambda m: o[m[0]], fmt.lower())
        if n == "TEXT":
            if re.fullmatch(r"0+(\.0+)?", T(a[1])):
                w, _, k = T(a[1]).partition("."); q = lambda v: f"{num(v):0{len(w) + (len(k) + 1 if k else 0)}.{len(k)}f}"
                return [q(v) for v in a[0]] if isinstance(a[0], list) else q(a[0])
            return [day(v, T(a[1])) for v in a[0]] if isinstance(a[0], list) else day(a[0], T(a[1]))
        if n in ("VLOOKUP", "XLOOKUP", "LOOKUP"):
            if n == "LOOKUP" or (n == "VLOOKUP" and (len(a) < 4 or a[3])): raise Unsupported(n + " without an exact match")
            keys, vals = (a[1][::a[1].w], a[1][I(2) - 1::a[1].w]) if n == "VLOOKUP" else (a[1], a[2])
            for x, y in zip(keys, vals):
                if x is not None and s.cmp(x, "=", a[0]): return y
            if n == "XLOOKUP" and len(a) > 3: return a[3]
            raise XlError("#N/A")
        if n == "INDEX" and len(a) == 3: g = a[0]; return g[(I(1) - 1) * g.w + I(2) - 1]
        if n == "MATCH":
            for k, v in enumerate(a[1], 1):
                if v is not None and s.cmp(v, "=", a[0]): return k
            raise XlError("#N/A")
        if n == "INDEX" and len(a) == 2: return li(a[0])[I(1) - 1]
        raise Unsupported(n)
