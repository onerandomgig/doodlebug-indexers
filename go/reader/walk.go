package main

import (
	"fmt"
	"go/ast"
	"go/constant"
	"go/token"
	"go/types"
	"regexp"

	"golang.org/x/tools/go/types/typeutil"

	"codeatlas/goindexer/frameworks"
)

// A walker reads the bodies of one file's functions: every call the type checker resolves, every
// function used as a value, and the function literals written inside, which are functions of their own.
type walker struct {
	r       *Reader
	file    int
	info    *types.Info
	litVars map[types.Object]*ast.FuncLit // variables that only ever hold one function literal
	called  map[ast.Node]bool             // what a call is made on, so it is not also a reference
	argOf   map[ast.Node]ast.Expr         // an argument of a call, by itself or the name it ends with
	held    map[*ast.FuncLit]bool         // literals put in a variable: calls of the variable are their edges
}

func (r *Reader) walkFile(f recordedFile) {
	w := &walker{r: r, file: f.index, info: f.pkg.TypesInfo, litVars: map[types.Object]*ast.FuncLit{},
		called: map[ast.Node]bool{}, argOf: map[ast.Node]ast.Expr{}, held: map[*ast.FuncLit]bool{}}
	w.findHeldLiterals(f.ast)
	// A command declared at package level, `var rootCmd = &cobra.Command{...}`, is in no function's body.
	for _, decl := range f.ast.Decls {
		if gen, ok := decl.(*ast.GenDecl); ok {
			ast.Inspect(gen, func(n ast.Node) bool {
				if lit, ok := n.(*ast.CompositeLit); ok {
					frameworks.Cobra(r.code, w.info, lit)
				}
				return true
			})
		}
	}
	for _, decl := range f.ast.Decls {
		if fn, ok := decl.(*ast.FuncDecl); ok && fn.Body != nil {
			if obj, ok := w.info.Defs[fn.Name].(*types.Func); ok {
				w.walk(r.funcs[obj], fn.Body)
			}
		}
	}
}

// findHeldLiterals notes `save := func() {...}`: a variable given a function literal once and never again.
func (w *walker) findHeldLiterals(file *ast.File) {
	times := map[types.Object]int{}
	ast.Inspect(file, func(n ast.Node) bool {
		if assign, ok := n.(*ast.AssignStmt); ok {
			for i, lhs := range assign.Lhs {
				id, ok := lhs.(*ast.Ident)
				if !ok {
					continue
				}
				obj := w.info.Defs[id]
				if obj == nil {
					obj = w.info.Uses[id]
				}
				times[obj]++
				if i < len(assign.Rhs) && len(assign.Lhs) == len(assign.Rhs) {
					if lit, ok := assign.Rhs[i].(*ast.FuncLit); ok && obj != nil {
						w.litVars[obj] = lit
					}
				}
			}
		}
		return true
	})
	for obj, lit := range w.litVars {
		if times[obj] > 1 {
			delete(w.litVars, obj)
		} else {
			w.held[lit] = true
		}
	}
}

func (w *walker) walk(fid int, body ast.Node) {
	ast.Inspect(body, func(n ast.Node) bool {
		switch n := n.(type) {
		case *ast.FuncLit:
			w.literal(fid, n)
			return false
		case *ast.CallExpr:
			w.call(fid, n)
		case *ast.CompositeLit:
			frameworks.Cobra(w.r.code, w.info, n)
		case *ast.Ident:
			w.ident(fid, n)
		case *ast.ForStmt:
			if n.Cond == nil && w.waitsInside(n.Body) {
				w.r.facts.Functions[fid].Repeats = true
			}
		case *ast.RangeStmt:
			if w.ticks(n.X) {
				w.r.facts.Functions[fid].Repeats = true
			}
		}
		return true
	})
}

// literal records a function literal as a function declared inside fid, named as Go names it in a
// stack trace (func1, func2, ...), and walks its body as its own.
func (w *walker) literal(fid int, lit *ast.FuncLit) {
	w.r.closure[fid]++
	name := fmt.Sprintf("func%d", w.r.closure[fid])
	sig, ok := w.info.TypeOf(lit).(*types.Signature)
	if !ok {
		sig = types.NewSignatureType(nil, nil, nil, nil, nil, false)
	}
	outer := fid
	cid := w.r.addFunc(w.file, name, w.r.names[fid]+"."+name, sig, nil, &outer, "", lit.Pos(), lit.End())
	w.r.lits[lit] = cid
	line := w.r.position(lit.Pos()).Line
	switch {
	case w.called[lit]: // func() { ... }(), or go func() { ... }()
		w.r.addSite(fid, lit.Pos(), Edge{To: cid, Line: line, Kind: "call"})
	case !w.held[lit]:
		w.r.addSite(fid, lit.Pos(), Edge{To: cid, Line: line, Kind: "reference"})
		if arg, ok := w.argOf[lit]; ok {
			w.r.handed = append(w.r.handed, handed{fn: fid, pos: arg.Pos(), at: Handed{Line: line, Name: name}})
		}
	}
	w.walk(cid, lit.Body)
}

func (w *walker) call(fid int, call *ast.CallExpr) {
	fun := ast.Unparen(call.Fun)
	w.called[fun] = true
	if sel, ok := fun.(*ast.SelectorExpr); ok {
		w.called[sel.Sel] = true
	}
	for _, arg := range call.Args {
		arg = ast.Unparen(arg)
		w.argOf[arg] = arg
		if sel, ok := arg.(*ast.SelectorExpr); ok {
			w.argOf[sel.Sel] = arg
		}
	}
	if tv, ok := w.info.Types[call.Fun]; ok && tv.IsType() {
		return // a conversion, such as http.HandlerFunc(h)
	}
	line := w.r.position(call.Lparen).Line
	switch callee := typeutil.Callee(w.info, call).(type) {
	case *types.Builtin:
	case *types.Func:
		if target := w.r.funcOf(callee); target >= 0 {
			w.r.addSite(fid, call.Lparen, Edge{To: target, Line: line, Kind: "call"})
			// v1.Use(AuthMiddleware()) or r.GET("/", s.handleList()): the call only makes the function
			// it hands over, which whoever receives it runs later.
			if arg, ok := w.argOf[call]; ok && makesFunction(callee) {
				w.r.handed = append(w.r.handed, handed{fn: fid, pos: arg.Pos(),
					at: Handed{Line: line, Name: w.r.facts.Functions[target].Name}})
			}
		} else {
			name := qualifiedName(callee.Origin())
			w.r.addExternal(fid, call.Lparen, External{Name: name, Line: line, Kind: "call"})
			if name == "time.NewTicker" || name == "time.Tick" {
				w.r.facts.Functions[fid].Repeats = true
			}
			w.r.gormCall(fid, call, callee, w.info, line)
		}
		for _, adapter := range frameworks.All {
			adapter.Visit(w.r.code, frameworks.Call{Expr: call, Callee: callee, Info: w.info, Fn: fid})
		}
	case *types.Var:
		if lit := w.litVars[callee]; lit != nil && w.r.litOf(lit) >= 0 {
			w.r.addSite(fid, call.Lparen, Edge{To: w.r.litOf(lit), Line: line, Kind: "call"})
		} else {
			w.r.dynamic[call.Lparen] = fid // a function value: the call graph may know what it holds
		}
	default:
		if _, isLit := fun.(*ast.FuncLit); !isLit {
			w.r.dynamic[call.Lparen] = fid
		}
	}
}

// ident records a function used as a value, `r.GET("/", list)` or `h.save`, and SQL held in a constant.
func (w *walker) ident(fid int, id *ast.Ident) {
	if w.called[id] {
		return
	}
	line := w.r.position(id.Pos()).Line
	target := -1
	switch obj := w.info.Uses[id].(type) {
	case *types.Func:
		target = w.r.funcOf(obj)
	case *types.Var:
		if lit := w.litVars[obj]; lit != nil {
			target = w.r.litOf(lit)
		}
	case *types.Const:
		w.sqlConstant(fid, obj, line)
	}
	if target < 0 {
		return
	}
	w.r.addSite(fid, id.Pos(), Edge{To: target, Line: line, Kind: "reference"})
	if arg, ok := w.argOf[id]; ok {
		w.r.handed = append(w.r.handed, handed{fn: fid, pos: arg.Pos(),
			at: Handed{Line: line, Name: w.r.facts.Functions[target].Name}})
	}
}

var sqlVerb = regexp.MustCompile(`(?i)\b(select|insert|update|delete)\b`)
var sqlClause = regexp.MustCompile(`(?i)\b(from|into|set|where|values|returning)\b`)

// sqlConstant keeps a package-level string constant of the repository's that reads as SQL, as sqlc's
// generated queries are: atlas/domain.py only reads a function's own text.
func (w *walker) sqlConstant(fid int, c *types.Const, line int) {
	if c.Pkg() == nil || c.Parent() != c.Pkg().Scope() || c.Val().Kind() != constant.String {
		return
	}
	if !w.r.record[w.r.position(c.Pos()).Filename] {
		return
	}
	text := constant.StringVal(c.Val())
	if sqlVerb.MatchString(text) && sqlClause.MatchString(text) {
		f := w.r.facts.Functions[fid]
		f.SQL = append(f.SQL, SQL{Text: text, Line: line})
	}
}

// waitsInside is true for the body of a `for { }` that waits: on a select, or with time.Sleep.
func (w *walker) waitsInside(body *ast.BlockStmt) bool {
	waits := false
	ast.Inspect(body, func(n ast.Node) bool {
		switch n := n.(type) {
		case *ast.FuncLit:
			return false
		case *ast.SelectStmt:
			waits = true
		case *ast.CallExpr:
			if f, ok := typeutil.Callee(w.info, n).(*types.Func); ok && qualifiedName(f) == "time.Sleep" {
				waits = true
			}
		}
		return !waits
	})
	return waits
}

// ticks is true for `range ticker.C` on a time.Ticker, and `range time.Tick(d)`.
func (w *walker) ticks(x ast.Expr) bool {
	switch x := ast.Unparen(x).(type) {
	case *ast.SelectorExpr:
		t := w.info.TypeOf(x.X)
		return x.Sel.Name == "C" && t != nil && types.TypeString(t, nil) == "*time.Ticker"
	case *ast.CallExpr:
		f, ok := typeutil.Callee(w.info, x).(*types.Func)
		return ok && qualifiedName(f) == "time.Tick"
	}
	return false
}

// makesFunction is true for a function whose one result is a function, such as a middleware factory.
func makesFunction(f *types.Func) bool {
	results := f.Type().(*types.Signature).Results()
	if results.Len() != 1 {
		return false
	}
	_, isFunc := results.At(0).Type().Underlying().(*types.Signature)
	return isFunc
}

func (r *Reader) addSite(fid int, pos token.Pos, edge Edge) {
	r.sites[fid] = append(r.sites[fid], site{pos, edge})
	f := r.facts.Functions[fid]
	for _, e := range f.Calls {
		if e == edge {
			return
		}
	}
	f.Calls = append(f.Calls, edge)
}

func (r *Reader) addExternal(fid int, pos token.Pos, call External) {
	r.externals[fid] = append(r.externals[fid], externalSite{pos, call})
	f := r.facts.Functions[fid]
	for _, e := range f.External {
		if e == call {
			return
		}
	}
	f.External = append(f.External, call)
}
