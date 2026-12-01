package frameworks

import (
	"go/ast"
	"go/constant"
	"go/token"
	"go/types"
	"strings"

	"golang.org/x/tools/go/types/typeutil"
)

// Code is what the reader tells adapters about the program, and what adapters tell it back: the
// routes found, and the functions that run on a schedule.
type Code struct {
	Fset *token.FileSet
	// The recorded function a declared function or a function literal is, or -1 for one outside the repository.
	FuncOfObj func(*types.Func) int
	FuncOfLit func(*ast.FuncLit) int
	// The calls and references function fn makes between two positions, as use-case edges.
	EdgesIn func(fn int, from, to token.Pos) []Edge
	// The recorded method a value of this type runs by this name, or -1.
	MethodOn func(t types.Type, name string) int

	Routes    []Route
	Scheduled map[int]bool       // functions a scheduler runs again and again
	Scheduler map[token.Pos]bool // where such a function is handed to the scheduler: not a callback

	values
	pending []pending
}

// A route as registered, before the paths of the routers it is registered on are known.
type pending struct {
	route  Route
	path   string
	recv   expr
	params func(string) string
	// The handlers' arguments: the calls written there are the use case's edges. They are read once
	// the whole function has been walked.
	from, to token.Pos
}

// An expression and the type information of the package it is in.
type expr struct {
	e    ast.Expr
	info *types.Info
}

// What the program does with values, collected once from every file, so a router's path can be
// followed from where it is made to where routes are registered on it.
type values struct {
	assigned map[types.Object][]expr       // variables and struct fields, and what is put in them
	returns  map[ast.Node][]expr           // a function's (or function literal's) first results
	callsTo  map[*types.Func][]Call        // every static call of a declared function
	params   map[*types.Var]param          // parameters, and whose they are
	nests    map[*ast.FuncLit]nest         // a function literal a router hands itself to: chi's Route
	mounts   map[*ast.CallExpr][]nest      // where a router made by this call is mounted
	decls    map[*types.Func]*ast.FuncDecl // declared functions, to find their returns
}

type param struct {
	fn    *types.Func  // a declared function's parameter
	lit   *ast.FuncLit // or a function literal's
	index int          // -1 for a method's receiver
}

type nest struct {
	recv expr
	path string
}

// NewCode starts an empty collection.
func NewCode(fset *token.FileSet) *Code {
	return &Code{Fset: fset, Scheduled: map[int]bool{}, Scheduler: map[token.Pos]bool{}, values: values{
		assigned: map[types.Object][]expr{}, returns: map[ast.Node][]expr{}, callsTo: map[*types.Func][]Call{},
		params: map[*types.Var]param{}, nests: map[*ast.FuncLit]nest{}, mounts: map[*ast.CallExpr][]nest{},
		decls: map[*types.Func]*ast.FuncDecl{},
	}}
}

// Collect notes the assignments, returns, calls and parameters of one file.
func (c *Code) Collect(file *ast.File, info *types.Info) {
	var holders []ast.Node // the functions being walked, innermost last
	ast.Inspect(file, func(n ast.Node) bool {
		if n == nil {
			holders = holders[:len(holders)-1]
			return true
		}
		holders = append(holders, n)
		switch n := n.(type) {
		case *ast.FuncDecl:
			if f, ok := info.Defs[n.Name].(*types.Func); ok {
				c.decls[f] = n
				c.noteParams(n.Recv, param{fn: f, index: -1}, info)
				c.noteParams(n.Type.Params, param{fn: f}, info)
			}
		case *ast.FuncLit:
			c.noteParams(n.Type.Params, param{lit: n}, info)
		case *ast.AssignStmt:
			if len(n.Lhs) == len(n.Rhs) {
				for i, lhs := range n.Lhs {
					c.assign(objectOf(lhs, info), expr{n.Rhs[i], info})
				}
			}
		case *ast.ValueSpec:
			for i, name := range n.Names {
				if i < len(n.Values) {
					c.assign(info.Defs[name], expr{n.Values[i], info})
				}
			}
		case *ast.CompositeLit: // &Server{mux: http.NewServeMux()}
			for _, el := range n.Elts {
				if kv, ok := el.(*ast.KeyValueExpr); ok {
					if key, ok := kv.Key.(*ast.Ident); ok {
						c.assign(info.Uses[key], expr{kv.Value, info})
					}
				}
			}
		case *ast.ReturnStmt:
			if fn := enclosingFunc(holders); fn != nil && len(n.Results) > 0 {
				c.returns[fn] = append(c.returns[fn], expr{n.Results[0], info})
			}
		case *ast.CallExpr:
			if f, ok := typeutil.Callee(info, n).(*types.Func); ok {
				c.callsTo[f.Origin()] = append(c.callsTo[f.Origin()], Call{Expr: n, Callee: f, Info: info})
			}
		}
		return true
	})
}

func (c *Code) noteParams(fields *ast.FieldList, p param, info *types.Info) {
	if fields == nil {
		return
	}
	index := 0
	for _, field := range fields.List {
		for _, name := range field.Names {
			if v, ok := info.Defs[name].(*types.Var); ok {
				if p.index != -1 {
					p.index = index
				}
				c.params[v] = p
			}
			index++
		}
		if len(field.Names) == 0 {
			index++
		}
	}
}

func (c *Code) assign(obj types.Object, value expr) {
	if obj != nil {
		c.assigned[obj] = append(c.assigned[obj], value)
	}
}

// enclosingFunc is the innermost function declaration or literal on the walk's stack.
func enclosingFunc(holders []ast.Node) ast.Node {
	for i := len(holders) - 1; i >= 0; i-- {
		switch holders[i].(type) {
		case *ast.FuncDecl, *ast.FuncLit:
			return holders[i]
		}
	}
	return nil
}

// objectOf is the variable or field an assignment's left side names.
func objectOf(e ast.Expr, info *types.Info) types.Object {
	switch e := ast.Unparen(e).(type) {
	case *ast.Ident:
		if obj := info.Defs[e]; obj != nil {
			return obj
		}
		return info.Uses[e]
	case *ast.SelectorExpr:
		if sel := info.Selections[e]; sel != nil && sel.Kind() == types.FieldVal {
			return sel.Obj()
		}
		return info.Uses[e.Sel]
	}
	return nil
}

// String is the value of a string the checker knows whole: a literal, a constant, or constants joined.
func String(info *types.Info, e ast.Expr) (string, bool) {
	tv, ok := info.Types[e]
	if !ok || tv.Value == nil || tv.Value.Kind() != constant.String {
		return "", false
	}
	return constant.StringVal(tv.Value), true
}

// FuncOf is the recorded function an expression names or is: a function literal, a function, or a method value.
func (c *Code) FuncOf(info *types.Info, e ast.Expr) int {
	switch e := ast.Unparen(e).(type) {
	case *ast.FuncLit:
		return c.FuncOfLit(e)
	case *ast.Ident:
		if f, ok := info.Uses[e].(*types.Func); ok {
			return c.FuncOfObj(f)
		}
	case *ast.SelectorExpr:
		if f, ok := info.Uses[e.Sel].(*types.Func); ok {
			return c.FuncOfObj(f)
		}
	}
	return -1
}

// Line of a position.
func (c *Code) Line(pos token.Pos) int {
	return c.Fset.Position(pos).Line
}

// register keeps a route until Finish knows the paths of the router it is on.
func (c *Code) register(route Route, path string, recv expr, params func(string) string, from, to token.Pos) {
	c.pending = append(c.pending, pending{route: route, path: path, recv: recv, params: params, from: from, to: to})
}

// Finish works out every pending route's full path, from the routers it is registered on.
func (c *Code) Finish() {
	seen := map[string]bool{}
	for _, p := range c.pending {
		if p.from.IsValid() {
			p.route.Edges = append(c.EdgesIn(p.route.Fn, p.from, p.to), p.route.Edges...)
		}
		for _, prefix := range c.prefixes(p.recv, 0) {
			route := p.route
			route.Path = joined(prefix, p.path)
			if p.params != nil {
				route.Path = p.params(route.Path)
			}
			key := route.Method + " " + route.Path + " " + c.Fset.Position(route.Pos).String()
			if !seen[key] {
				seen[key] = true
				c.Routes = append(c.Routes, route)
			}
		}
	}
	c.pending = nil
}

// joined puts paths together with one slash between parts: "/api" and "users/" are "/api/users".
func joined(parts ...string) string {
	var kept []string
	for _, p := range parts {
		if p = strings.Trim(p, "/"); p != "" {
			kept = append(kept, p)
		}
	}
	return "/" + strings.Join(kept, "/")
}

// The most prefixes one router can have, and how far a router is followed back through the code.
const mostPrefixes, deepest = 16, 12

// prefixes are the paths a router is at: "" for a router made and used as it is, "/api" for a group
// made with r.Group("/api"), and for a router handed to a function, every path it is handed in at.
func (c *Code) prefixes(x expr, depth int) []string {
	if x.e == nil || depth > deepest {
		return []string{""}
	}
	var found []string
	switch e := ast.Unparen(x.e).(type) {
	case *ast.StarExpr:
		return c.prefixes(expr{e.X, x.info}, depth+1)
	case *ast.UnaryExpr:
		return c.prefixes(expr{e.X, x.info}, depth+1)
	case *ast.Ident, *ast.SelectorExpr:
		obj := objectOf(e, x.info)
		if v, ok := obj.(*types.Var); ok {
			if p, ok := c.params[v]; ok {
				found = c.paramPrefixes(p, depth)
				break
			}
		}
		for _, value := range c.assigned[obj] {
			found = append(found, c.prefixes(value, depth+1)...)
		}
	case *ast.CallExpr:
		found = c.callPrefixes(expr{e, x.info}, e, depth)
	}
	return capped(found)
}

func (c *Code) callPrefixes(x expr, call *ast.CallExpr, depth int) []string {
	f, ok := typeutil.Callee(x.info, call).(*types.Func)
	if !ok {
		return nil
	}
	for _, r := range routers() {
		if !inPackages(f, r.Packages) {
			continue
		}
		if r.creates(f) {
			return c.mountPrefixes(call, depth)
		}
		if index, ok := r.Derive[f.Name()]; ok && receiverName(f) != "" {
			sub := ""
			if index >= 0 && index < len(call.Args) {
				sub, _ = String(x.info, call.Args[index])
			}
			var found []string
			for _, base := range c.prefixes(expr{selectorX(call), x.info}, depth+1) {
				found = append(found, joined(base, sub))
			}
			return found
		}
	}
	// A function of the repository's own that returns a router: the routers it returns.
	var found []string
	if decl := c.decls[f.Origin()]; decl != nil {
		for _, value := range c.returns[decl] {
			found = append(found, c.prefixes(value, depth+1)...)
		}
	}
	return found
}

// A router a call makes is at the root, unless it is mounted under a path somewhere.
func (c *Code) mountPrefixes(call *ast.CallExpr, depth int) []string {
	mounts := c.mounts[call]
	if len(mounts) == 0 {
		return []string{""}
	}
	var found []string
	for _, m := range mounts {
		for _, base := range c.prefixes(m.recv, depth+1) {
			found = append(found, joined(base, m.path))
		}
	}
	return found
}

// A router handed in as a parameter is at whatever paths the callers hand in.
func (c *Code) paramPrefixes(p param, depth int) []string {
	if p.lit != nil {
		if n, ok := c.nests[p.lit]; ok {
			var found []string
			for _, base := range c.prefixes(n.recv, depth+1) {
				found = append(found, joined(base, n.path))
			}
			return found
		}
		return []string{""}
	}
	var found []string
	for _, call := range c.callsTo[p.fn.Origin()] {
		var arg ast.Expr
		if p.index == -1 {
			arg = selectorX(call.Expr)
		} else if p.index < len(call.Expr.Args) {
			arg = call.Expr.Args[p.index]
		}
		if arg != nil {
			found = append(found, c.prefixes(expr{arg, call.Info}, depth+1)...)
		}
	}
	if len(found) == 0 {
		return []string{""}
	}
	return found
}

// mount notes that the routers `mounted` evaluates to are served under recv's paths plus path.
func (c *Code) mount(recv expr, path string, mounted expr) {
	for _, made := range c.made(mounted, 0) {
		c.mounts[made] = append(c.mounts[made], nest{recv: recv, path: path})
	}
}

// made are the calls that make the routers an expression can be.
func (c *Code) made(x expr, depth int) []*ast.CallExpr {
	if x.e == nil || depth > deepest {
		return nil
	}
	var found []*ast.CallExpr
	switch e := ast.Unparen(x.e).(type) {
	case *ast.StarExpr:
		return c.made(expr{e.X, x.info}, depth+1)
	case *ast.UnaryExpr:
		return c.made(expr{e.X, x.info}, depth+1)
	case *ast.Ident, *ast.SelectorExpr:
		for _, value := range c.assigned[objectOf(e, x.info)] {
			found = append(found, c.made(value, depth+1)...)
		}
	case *ast.CallExpr:
		f, ok := typeutil.Callee(x.info, e).(*types.Func)
		if !ok {
			return nil
		}
		for _, r := range routers() {
			if inPackages(f, r.Packages) && r.creates(f) {
				return []*ast.CallExpr{e}
			}
		}
		if decl := c.decls[f.Origin()]; decl != nil {
			for _, value := range c.returns[decl] {
				found = append(found, c.made(value, depth+1)...)
			}
		}
	}
	return found
}

func capped(found []string) []string {
	seen, kept := map[string]bool{}, []string{}
	for _, p := range found {
		if !seen[p] && len(kept) < mostPrefixes {
			seen[p] = true
			kept = append(kept, p)
		}
	}
	if len(kept) == 0 {
		return []string{""}
	}
	return kept
}

// selectorX is what a method is called on: r in r.GET(...).
func selectorX(call *ast.CallExpr) ast.Expr {
	if sel, ok := ast.Unparen(call.Fun).(*ast.SelectorExpr); ok {
		return sel.X
	}
	return nil
}
