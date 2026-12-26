"""Moteur OCL (sous-ensemble) : analyse syntaxique, typage statique, évaluation.

Couvert : self implicite, navigation, opérateurs logiques/arithmétiques, if, let,
collections littérales, allInstances, oclIsKindOf/TypeOf/AsType, itérateurs usuels.
Non couvert : pre/post, def, tuples, `iterate`, messages, qualificateurs.
Extension : les EDate sont comparables avec <, <=, >, >=.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import pyecore.ecore as E

from .schemas import Index, Metamodel


class OclError(Exception):
    """Erreur de syntaxe ou de typage."""


class OclInvalid(Exception):
    """Valeur `invalid` à l'exécution (navigation sur null, division par zéro...)."""


# --- Syntaxe ----------------------------------------------------------------
TOKEN = re.compile(r"""
    (?P<ws>\s+|--[^\n]*)
  | (?P<real>\d+\.\d+(?:[eE][+-]?\d+)?)
  | (?P<int>\d+)
  | (?P<str>'(?:[^'\\]|\\.|'')*')
  | (?P<id>[^\W\d]\w*)
  | (?P<op>->|::|<>|<=|>=|\.\.|[-+*/=<>().,|:{}])
""", re.X)

KEYWORDS = {"and", "or", "xor", "not", "implies", "if", "then", "else", "endif", "let", "in",
            "true", "false", "null", "invalid"}
COLLECTIONS = {"Set", "Bag", "Sequence", "OrderedSet", "Collection"}
ITERATORS = {"forAll", "exists", "select", "reject", "collect", "isUnique", "one", "any",
             "sortedBy", "closure"}


@dataclass
class Node:
    kind: str                       # lit, name, enum, coll, nav, call, arrow, iter, un, bin, if, let
    name: str = ""
    kids: list["Node"] = field(default_factory=list)
    value: Any = None               # littéral, ou noms des variables d'itération


def tokenize(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise OclError(f"caractère inattendu {text[pos]!r} en position {pos}")
        if m.lastgroup != "ws":
            kind = "kw" if m.lastgroup == "id" and m.group() in KEYWORDS else m.lastgroup
            out.append((kind, m.group()))
        pos = m.end()
    return out + [("eof", "fin de l'expression")]


class Parser:
    # Du moins prioritaire au plus prioritaire (OCL 2.4, §7.4.7)
    LEVELS = [{"implies"}, {"xor"}, {"or"}, {"and"}, {"=", "<>"}, {"<", ">", "<=", ">="},
              {"+", "-"}, {"*", "/"}]

    def __init__(self, text: str):
        self.toks = tokenize(text)
        self.i = 0

    @property
    def cur(self):
        return self.toks[self.i]

    def at(self, *values):
        return self.cur[0] in ("op", "kw") and self.cur[1] in values

    def accept(self, value):
        if self.at(value):
            self.i += 1
            return True
        return False

    def expect(self, value):
        if not self.accept(value):
            raise OclError(f"{value!r} attendu, trouvé {self.cur[1]!r}")

    def ident(self):
        kind, text = self.cur
        if kind != "id":
            raise OclError(f"identifiant attendu, trouvé {text!r}")
        self.i += 1
        return text

    def parse(self) -> Node:
        node = self.expr()
        if self.cur[0] != "eof":
            raise OclError(f"texte inattendu après l'expression : {self.cur[1]!r}")
        return node

    def expr(self) -> Node:
        if self.accept("let"):
            var = self.ident()
            if self.accept(":"):
                if self.at("="):
                    raise OclError("':=' n'existe pas en OCL, écrire « let x : Type = valeur in ... »")
                self.type_name()
            self.expect("=")
            value = self.expr()
            self.expect("in")
            return Node("let", var, [value, self.expr()])
        return self.binary(0)

    def binary(self, level) -> Node:
        if level == len(self.LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        while self.at(*self.LEVELS[level]):
            op = self.cur[1]
            self.i += 1
            right = self.expr() if self.at("let") else self.binary(level + 1)
            left = Node("bin", op, [left, right])
        return left

    def unary(self) -> Node:
        for op in ("not", "-"):
            if self.accept(op):
                return Node("un", op, [self.unary()])
        return self.postfix()

    def postfix(self) -> Node:
        node = self.primary()
        while True:
            if self.accept("."):
                name = self.ident()
                if self.accept("("):
                    node = Node("call", name, [node, *self.args()])
                else:
                    node = Node("nav", name, [node])
            elif self.accept("->"):
                name = self.ident()
                self.expect("(")
                if name in ITERATORS:
                    variables = self.iter_vars()
                    body = self.expr()
                    self.expect(")")
                    node = Node("iter", name, [node, body], variables)
                else:
                    node = Node("arrow", name, [node, *self.args()])
            else:
                return node

    def iter_vars(self) -> list[str]:
        """Lit `x, y : T |` s'il est présent, sinon revient en arrière."""
        start, names = self.i, []
        try:
            while True:
                names.append(self.ident())
                if self.accept(":"):
                    self.type_name()
                if not self.accept(","):
                    break
            if self.accept("|"):
                return names
        except OclError:
            pass
        self.i = start
        return []

    def type_name(self):
        self.ident()
        while self.accept("::"):
            self.ident()
        if self.accept("("):
            self.type_name()
            self.expect(")")

    def args(self) -> list[Node]:
        out = []
        if self.accept(")"):
            return out
        while True:
            out.append(self.expr())
            if self.accept(")"):
                return out
            self.expect(",")

    def primary(self) -> Node:
        kind, text = self.cur
        if kind == "int":
            self.i += 1
            return Node("lit", "Integer", value=int(text))
        if kind == "real":
            self.i += 1
            return Node("lit", "Real", value=float(text))
        if kind == "str":
            self.i += 1
            return Node("lit", "String", value=re.sub(r"\\(.)|''", lambda m: m.group(1) or "'", text[1:-1]))
        if self.accept("true") or self.accept("false"):
            return Node("lit", "Boolean", value=text == "true")
        if self.accept("null"):
            return Node("lit", "Void")
        if self.accept("("):
            node = self.expr()
            self.expect(")")
            return node
        if self.accept("if"):
            cond = self.expr()
            self.expect("then")
            yes = self.expr()
            self.expect("else")
            no = self.expr()
            self.expect("endif")
            return Node("if", kids=[cond, yes, no])
        name = self.ident()
        if name in COLLECTIONS and self.accept("{"):
            items = []
            while not self.accept("}"):
                if items:
                    self.expect(",")
                items.append(self.expr())
            return Node("coll", name, items)
        if self.accept("::"):
            parts = [name, self.ident()]
            while self.accept("::"):
                parts.append(self.ident())
            return Node("enum", parts[-1], value=parts[-2])
        if self.accept("("):  # opération sur self implicite
            return Node("call", name, [Node("name", "self"), *self.args()])
        return Node("name", name)


# --- Typage -----------------------------------------------------------------
@dataclass(frozen=True)
class T:
    kind: str                       # Integer Real String Boolean Date Void Class Enum Type ou collection
    name: str = ""
    elem: Optional["T"] = None

    def __str__(self):
        return f"{self.kind}({self.elem})" if self.elem else self.name or self.kind


INT, REAL, STR, BOOL, DATE, VOID = (T(k) for k in ("Integer", "Real", "String", "Boolean", "Date", "Void"))
ATTR_TYPES = {"EString": STR, "EInt": INT, "ELong": INT, "EFloat": REAL, "EDouble": REAL,
              "EBoolean": BOOL, "EDate": DATE}
NUMERIC = ("Integer", "Real")

STRING_OPS = {"size": ([], INT), "concat": ([STR], STR), "toUpper": ([], STR), "toLower": ([], STR),
              "toUpperCase": ([], STR), "toLowerCase": ([], STR), "trim": ([], STR),
              "substring": ([INT, INT], STR), "matches": ([STR], BOOL),
              "startsWith": ([STR], BOOL), "endsWith": ([STR], BOOL)}


class Checker:
    def __init__(self, mm: Metamodel):
        self.idx = Index(mm)

    def check_invariant(self, node: Node, context: str) -> None:
        t = self.check(node, {"self": T("Class", context)}, ["self"])
        if t.kind != "Boolean":
            raise OclError(f"un invariant doit être Boolean, celui-ci est de type {t}")

    def conforms(self, a: T, b: T) -> bool:
        if a == b or a.kind == "Void" or b.kind == "Void":
            return True
        if a.kind == "Integer" and b.kind == "Real":
            return True
        if a.kind == b.kind == "Class":
            return self.idx.conforms(a.name, b.name)
        if a.elem and b.elem and a.kind == b.kind:
            return self.conforms(a.elem, b.elem)
        return False

    def related(self, a, b):
        return self.conforms(a, b) or self.conforms(b, a)

    def common(self, a: T, b: T) -> T:
        if self.conforms(a, b):
            return a if b.kind == "Void" else b
        if self.conforms(b, a):
            return a
        if a.kind == b.kind == "Class":
            for c in self.idx.ancestors(a.name):
                if self.idx.conforms(b.name, c):
                    return T("Class", c)
        raise OclError(f"types incompatibles : {a} et {b}")

    def feature(self, t: T, name: str) -> Optional[T]:
        if t.kind != "Class":
            return None
        a = self.idx.attributes(t.name).get(name)
        r = self.idx.references(t.name).get(name)
        if a:
            base = ATTR_TYPES.get(a.type) or T("Enum", a.type)
            return base if a.upper == 1 else T("Sequence", elem=base)
        if r:
            base = T("Class", r.target)
            return base if r.upper == 1 else T("OrderedSet", elem=base)
        return None

    def navigate(self, t: T, name: str) -> T:
        if t.elem:  # collecte implicite
            inner = self.navigate(t.elem, name)
            kind = "Sequence" if t.kind in ("Sequence", "OrderedSet") else "Bag"
            return T(kind, elem=inner.elem or inner)
        found = self.feature(t, name)
        if not found:
            hint = ""
            if t.kind == "Class":
                known = [*self.idx.attributes(t.name), *self.idx.references(t.name)]
                hint = f" (disponibles : {', '.join(known) or 'aucune'})"
            raise OclError(f"propriété {name!r} inconnue sur {t}{hint}")
        return found

    def want(self, t: T, kinds, what: str):
        if t.kind not in kinds:
            raise OclError(f"{what} : {' ou '.join(kinds)} attendu, trouvé {t}")

    def check(self, n: Node, env: dict[str, T], implicit: list[str]) -> T:
        return getattr(self, "t_" + n.kind)(n, env, implicit)

    def t_lit(self, n, env, imp):
        return T(n.name)

    def t_name(self, n, env, imp):
        if n.name in env:
            return env[n.name]
        for source in reversed(imp):
            found = self.feature(env[source], n.name)
            if found:
                n.kind, n.kids = "nav", [Node("name", source)]  # résolution du self implicite
                return found
        if n.name in self.idx.classes:
            return T("Type", n.name)
        raise OclError(f"nom inconnu : {n.name!r}")

    def t_enum(self, n, env, imp):
        if n.value in self.idx.enums:
            if n.name not in self.idx.enums[n.value].literals:
                raise OclError(f"littéral inconnu {n.value}::{n.name}")
            return T("Enum", n.value)
        if n.name in self.idx.classes:
            return T("Type", n.name)
        raise OclError(f"énumération inconnue : {n.value!r}")

    def t_coll(self, n, env, imp):
        elem = VOID
        for k in n.kids:
            elem = self.common(elem, self.check(k, env, imp))
        return T(n.name, elem=elem)

    def t_let(self, n, env, imp):
        return self.check(n.kids[1], {**env, n.name: self.check(n.kids[0], env, imp)}, imp)

    def t_if(self, n, env, imp):
        self.want(self.check(n.kids[0], env, imp), ["Boolean"], "condition du if")
        return self.common(self.check(n.kids[1], env, imp), self.check(n.kids[2], env, imp))

    def t_un(self, n, env, imp):
        t = self.check(n.kids[0], env, imp)
        self.want(t, ["Boolean"] if n.name == "not" else NUMERIC, f"opérande de {n.name!r}")
        return t

    def t_bin(self, n, env, imp):
        a, b = (self.check(k, env, imp) for k in n.kids)
        what = f"opérande de {n.name!r}"
        if n.name in ("and", "or", "xor", "implies"):
            self.want(a, ["Boolean"], what)
            self.want(b, ["Boolean"], what)
            return BOOL
        if n.name in ("=", "<>"):
            if not self.related(a, b):
                raise OclError(f"comparaison entre types incompatibles : {a} {n.name} {b}")
            return BOOL
        if n.name in ("<", ">", "<=", ">="):
            self.want(a, [*NUMERIC, "String", "Date"], what)
            self.want(b, NUMERIC if a.kind in NUMERIC else [a.kind], what)
            return BOOL
        if n.name == "+" and a.kind == "String":
            self.want(b, ["String"], what)
            return STR
        self.want(a, NUMERIC, what)
        self.want(b, NUMERIC, what)
        return REAL if n.name == "/" or REAL in (a, b) else INT

    def t_nav(self, n, env, imp):
        return self.navigate(self.check(n.kids[0], env, imp), n.name)

    def arity(self, n, args, count):
        if len(args) != count:
            raise OclError(f"{n.name} attend {count} argument(s), {len(args)} fourni(s)")

    def t_call(self, n, env, imp):
        t = self.check(n.kids[0], env, imp)
        args = [self.check(k, env, imp) for k in n.kids[1:]]
        if n.name in ("oclIsUndefined", "oclIsInvalid"):
            self.arity(n, args, 0)
            return BOOL
        if n.name in ("oclIsTypeOf", "oclIsKindOf", "oclAsType"):
            self.arity(n, args, 1)
            self.want(args[0], ["Type"], f"argument de {n.name}")
            self.want(t, ["Class"], f"source de {n.name}")
            target = T("Class", args[0].name)
            if not self.related(t, target):
                raise OclError(f"{n.name} : {t} et {target} n'ont aucun lien d'héritage")
            return target if n.name == "oclAsType" else BOOL
        if t.kind == "Type":
            if n.name == "allInstances":
                self.arity(n, args, 0)
                return T("Set", elem=T("Class", t.name))
        elif t.kind == "String" and n.name in STRING_OPS:
            params, result = STRING_OPS[n.name]
            self.arity(n, args, len(params))
            for a, p in zip(args, params):
                self.want(a, [p.kind], f"argument de {n.name}")
            return result
        elif t.kind in NUMERIC:
            if n.name in ("abs", "floor", "round"):
                self.arity(n, args, 0)
                return t if n.name == "abs" else INT
            if n.name in ("max", "min"):
                self.arity(n, args, 1)
                self.want(args[0], NUMERIC, f"argument de {n.name}")
                return self.common(t, args[0])
            if n.name in ("div", "mod") and t == INT:
                self.arity(n, args, 1)
                self.want(args[0], ["Integer"], f"argument de {n.name}")
                return INT
        raise OclError(f"opération {n.name!r} inconnue sur {t}"
                       + (" (utiliser '->' sur une collection)" if t.elem else ""))

    def t_arrow(self, n, env, imp):
        src = self.check(n.kids[0], env, imp)
        if src.kind == "Type":
            raise OclError(f"{n.name} appliqué au type {src} : utiliser {src}.allInstances()")
        if not src.elem:
            src = T("Set", elem=src)
        args = [self.check(k, env, imp) for k in n.kids[1:]]
        name = n.name
        if name in ("size", "isEmpty", "notEmpty", "sum", "max", "min", "first", "last", "flatten",
                    "asSet", "asBag", "asSequence", "asOrderedSet"):
            self.arity(n, args, 0)
            if name == "size":
                return INT
            if name in ("isEmpty", "notEmpty"):
                return BOOL
            if name in ("sum", "max", "min"):
                self.want(src.elem, NUMERIC, f"éléments de {name}")
                return src.elem
            if name in ("first", "last"):
                self.want(src, ["Sequence", "OrderedSet"], f"source de {name}")
                return src.elem
            if name == "flatten":
                inner = src.elem
                while inner.elem:
                    inner = inner.elem
                return T(src.kind, elem=inner)
            return T(name[2:], elem=src.elem)
        if name in ("includes", "excludes", "count", "including", "excluding", "indexOf", "at"):
            self.arity(n, args, 1)
            if name == "at":
                self.want(src, ["Sequence", "OrderedSet"], "source de at")
                self.want(args[0], ["Integer"], "argument de at")
                return src.elem
            if not self.related(args[0], src.elem):
                raise OclError(f"{name} : {args[0]} incompatible avec les éléments {src.elem}")
            if name in ("includes", "excludes"):
                return BOOL
            return INT if name in ("count", "indexOf") else T(src.kind, elem=self.common(src.elem, args[0]))
        if name in ("includesAll", "excludesAll", "union", "intersection"):
            self.arity(n, args, 1)
            if not args[0].elem:
                raise OclError(f"{name} attend une collection, trouvé {args[0]}")
            elem = self.common(src.elem, args[0].elem)
            return BOOL if name.endswith("All") else T(src.kind, elem=elem)
        hint = " (sur un objet ou une valeur, écrire « x.oclIsUndefined() » avec un point)" if "Undefined" in name else ""
        raise OclError(f"opération de collection inconnue : {name!r}{hint}")

    def t_iter(self, n, env, imp):
        src = self.check(n.kids[0], env, imp)
        if src.kind == "Type":
            raise OclError(f"{n.name} appliqué au type {src} : utiliser {src}.allInstances()")
        if not src.elem:
            src = T("Set", elem=src)
        if len(n.value) > 1 and n.name not in ("forAll", "exists"):
            raise OclError(f"{n.name} n'accepte qu'une variable d'itération")
        if not n.value:
            n.value = [f"${len(env)}"]  # variable implicite, nom impossible à écrire
            imp = [*imp, n.value[0]]
        body = self.check(n.kids[1], {**env, **{v: src.elem for v in n.value}}, imp)
        if n.name in ("forAll", "exists", "select", "reject", "one", "any"):
            self.want(body, ["Boolean"], f"corps de {n.name}")
        if n.name in ("forAll", "exists", "isUnique", "one"):
            return BOOL
        if n.name in ("select", "reject"):
            return src
        if n.name == "any":
            return src.elem
        if n.name == "sortedBy":
            self.want(body, [*NUMERIC, "String", "Date"], "corps de sortedBy")
            return T("OrderedSet" if "Set" in src.kind else "Sequence", elem=src.elem)
        if n.name == "closure":
            if not self.conforms(body.elem or body, src.elem):
                raise OclError(f"closure : {body} n'est pas conforme à {src.elem}")
            return T("OrderedSet", elem=src.elem)
        kind = "Sequence" if src.kind in ("Sequence", "OrderedSet") else "Bag"
        return T(kind, elem=body.elem or body)  # collect aplatit


# --- Évaluation -------------------------------------------------------------
class _Literal:
    """Littéral d'énumération cité dans une contrainte."""

    def __init__(self, name):
        self.name = name


def _key(v):
    """Clé d'égalité OCL : identité pour les objets, valeur sinon (1 = 1.0, mais true <> 1)."""
    if isinstance(v, list):
        return ("list", tuple(_key(x) for x in v))
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, (_Literal, E.EEnumLiteral)):
        return ("enum", v.name)
    if isinstance(v, E.EObject):
        return ("obj", id(v))
    return ("val", v)


def _unique(items):
    return list({_key(v): v for v in reversed(items)}.values())[::-1]


class Evaluator:
    """Évalue un arbre déjà typé (le typage résout les noms implicites)."""

    def __init__(self, mm: Metamodel, objects: list[E.EObject]):
        self.idx = Index(mm)
        self.objects = objects

    def holds(self, node: Node, obj: E.EObject) -> bool:
        return self.boolean(self.ev(node, {"self": obj}))

    def is_kind(self, obj, cls):
        return self.idx.conforms(obj.eClass.name, cls)

    def boolean(self, v) -> bool:
        if not isinstance(v, bool):
            raise OclInvalid("booléen indéfini (null)")
        return v

    def coll(self, v) -> list:
        return v if isinstance(v, list) else [] if v is None else [v]

    def ev(self, n: Node, env):
        return getattr(self, "e_" + n.kind)(n, env)

    def e_lit(self, n, env):
        return n.value

    def e_name(self, n, env):
        return env[n.name] if n.name in env else n.name  # sinon : nom de type

    def e_enum(self, n, env):
        return _Literal(n.name) if n.value in self.idx.enums else n.name

    def e_coll(self, n, env):
        items = [self.ev(k, env) for k in n.kids]
        return _unique(items) if "Set" in n.name else items

    def e_let(self, n, env):
        return self.ev(n.kids[1], {**env, n.name: self.ev(n.kids[0], env)})

    def e_if(self, n, env):
        return self.ev(n.kids[1 if self.boolean(self.ev(n.kids[0], env)) else 2], env)

    def e_un(self, n, env):
        v = self.ev(n.kids[0], env)
        if n.name == "not":
            return not self.boolean(v)
        return -self.number(v)

    def number(self, v):
        if v is None:
            raise OclInvalid("calcul sur null")
        return v

    def e_bin(self, n, env):
        op = n.name
        if op in ("and", "or", "implies"):
            return self.logic(op, n.kids, env)
        a, b = (self.ev(k, env) for k in n.kids)
        if op == "xor":
            return self.boolean(a) != self.boolean(b)
        if op in ("=", "<>"):
            return (_key(a) == _key(b)) == (op == "=")
        if a is None or b is None:
            raise OclInvalid(f"opérande null pour {op!r}")
        if op == "/":
            if b == 0:
                raise OclInvalid("division par zéro")
            return a / b
        return {"<": lambda: a < b, ">": lambda: a > b, "<=": lambda: a <= b, ">=": lambda: a >= b,
                "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b}[op]()

    def logic(self, op, kids, env):
        """Logique OCL : un opérande peut décider seul même si l'autre est invalide."""
        decisive = [(False, False), (False, False)] if op == "and" else \
                   [(True, True), (True, True)] if op == "or" else [(False, True), (True, True)]
        error = None
        for kid, (value, result) in zip(kids, decisive):
            try:
                if self.boolean(self.ev(kid, env)) == value:
                    return result
            except OclInvalid as exc:
                error = exc
        if error:
            raise error
        return op == "and"

    def e_nav(self, n, env):
        return self.get(self.ev(n.kids[0], env), n.name)

    def get(self, v, name):
        if v is None:
            raise OclInvalid(f"navigation '.{name}' sur null")
        if isinstance(v, list):
            return self.flat([self.get(x, name) for x in v])
        value = v.eGet(name)
        return list(value) if isinstance(value, E.ECollection) else value

    def flat(self, items):
        out = []
        for x in items:
            if isinstance(x, list):
                out += self.flat(x)
            elif x is not None:
                out.append(x)
        return out

    def e_call(self, n, env):
        name = n.name
        if name in ("oclIsUndefined", "oclIsInvalid"):
            try:
                return self.ev(n.kids[0], env) is None and name == "oclIsUndefined"
            except OclInvalid:
                return True
        src, *args = (self.ev(k, env) for k in n.kids)
        if name == "allInstances":
            return [o for o in self.objects if self.is_kind(o, src)]
        if src is None or None in args:
            raise OclInvalid(f"appel de {name} avec null")
        if name == "oclIsTypeOf":
            return src.eClass.name == args[0]
        if name == "oclIsKindOf":
            return self.is_kind(src, args[0])
        if name == "oclAsType":
            if not self.is_kind(src, args[0]):
                raise OclInvalid(f"conversion impossible vers {args[0]}")
            return src
        if name == "substring":
            lo, hi = args
            if not 1 <= lo <= hi <= len(src):
                raise OclInvalid("bornes de substring")
            return src[lo - 1:hi]
        if name in ("div", "mod"):
            if args[0] == 0:
                raise OclInvalid("division par zéro")
            q = abs(src) // abs(args[0]) * (1 if (src < 0) == (args[0] < 0) else -1)
            return q if name == "div" else src - args[0] * q
        if name == "matches":
            try:
                return re.fullmatch(args[0], src) is not None
            except re.error as exc:
                raise OclInvalid(f"expression régulière incorrecte : {exc}")
        ops = {"size": len, "concat": lambda s, x: s + x, "toUpper": str.upper, "toLower": str.lower,
               "toUpperCase": str.upper, "toLowerCase": str.lower, "trim": str.strip,
               "startsWith": str.startswith, "endsWith": str.endswith, "abs": abs,
               "floor": math.floor, "round": lambda x: math.floor(x + 0.5), "max": max, "min": min}
        return ops[name](src, *args)

    def e_arrow(self, n, env):
        src, *args = (self.ev(k, env) for k in n.kids)
        src, name = self.coll(src), n.name
        keys = [_key(v) for v in src]
        if name == "size":
            return len(src)
        if name in ("isEmpty", "notEmpty"):
            return (not src) == (name == "isEmpty")
        if name == "sum":
            return sum(src)
        if name in ("max", "min", "first", "last"):
            if not src:
                raise OclInvalid(f"{name} sur une collection vide")
            return {"max": max, "min": min, "first": lambda s: s[0], "last": lambda s: s[-1]}[name](src)
        if name == "flatten":
            return self.flat(src)
        if name in ("asSet", "asOrderedSet"):
            return _unique(src)
        if name in ("asBag", "asSequence"):
            return src
        arg = args[0]
        if name == "at":
            if arg is None or not 1 <= arg <= len(src):
                raise OclInvalid("indice hors limites")
            return src[arg - 1]
        if name in ("includes", "excludes"):
            return (_key(arg) in keys) == (name == "includes")
        if name == "count":
            return keys.count(_key(arg))
        if name == "indexOf":
            if _key(arg) not in keys:
                raise OclInvalid("indexOf : élément absent")
            return keys.index(_key(arg)) + 1
        if name == "excluding":
            return [v for v in src if _key(v) != _key(arg)]
        dedupe = _unique if len(set(keys)) == len(keys) else list
        if name == "including":
            return dedupe([*src, arg])
        other = self.coll(arg)
        okeys = {_key(v) for v in other}
        if name == "includesAll":
            return okeys <= set(keys)
        if name == "excludesAll":
            return not okeys & set(keys)
        if name == "intersection":
            return [v for v in src if _key(v) in okeys]
        return dedupe([*src, *other])  # union

    def e_iter(self, n, env):
        src, name, body = self.coll(self.ev(n.kids[0], env)), n.name, n.kids[1]

        def run(*values):
            return self.ev(body, {**env, **dict(zip(n.value, values))})

        if name in ("forAll", "exists"):
            combos = [()]
            for _ in n.value:
                combos = [(*c, v) for c in combos for v in src]
            decisive, error = name == "exists", None
            for c in combos:
                try:
                    if self.boolean(run(*c)) == decisive:
                        return decisive
                except OclInvalid as exc:
                    error = exc
            if error:
                raise error
            return not decisive
        if name == "closure":
            out, todo = {}, list(src)
            while todo:
                for v in self.coll(run(todo.pop(0))):
                    if _key(v) not in out:
                        out[_key(v)] = v
                        todo.append(v)
            return list(out.values())
        results = [run(v) for v in src]
        if name == "collect":
            return self.flat(results)
        if name == "isUnique":
            return len({_key(r) for r in results}) == len(results)
        if name == "sortedBy":
            if None in results:
                raise OclInvalid("sortedBy sur null")
            return [v for _, v in sorted(zip(results, src), key=lambda p: p[0])]
        kept = [v for v, r in zip(src, results) if self.boolean(r) != (name == "reject")]
        if name == "one":
            return len(kept) == 1
        if name == "any":
            return kept[0] if kept else None
        return kept


def compile_invariant(body: str, context: str, mm: Metamodel) -> Node:
    """Analyse et type un invariant ; lève OclError."""
    node = Parser(body).parse()
    Checker(mm).check_invariant(node, context)
    return node
