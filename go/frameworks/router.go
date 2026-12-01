package frameworks

import (
	"go/ast"
	"go/token"
	"go/types"
	"regexp"
	"strings"
)

// A Router describes a web framework that registers routes by calling methods on a router value:
// r.GET("/x", handler). Each framework's file fills one in; Visit does the rest.
type Router struct {
	Packages  []string
	Receivers []string          // the router types whose methods register routes: Engine, RouterGroup
	Create    []string          // package functions that make a router: gin.Default, chi.NewRouter
	Derive    map[string]int    // methods that make a router under a path, by the path's argument (-1: no path)
	Verbs     map[string]string // methods that register a route, by the HTTP method ("" when the path says it)
	ByMethod  map[string]bool   // methods whose first argument is the HTTP method and second the path
	Methods   map[string]bool   // methods whose first argument is a list of HTTP methods: echo's Match
	Nest      map[string]int    // methods that hand a function the router to register on, by the path's argument
	Mount     map[string]bool   // methods that serve another router under a path: chi's Mount
	Default   []string          // package functions that register on a default router: http.HandleFunc
	Pattern   func(string) (method, path string)
	Params    func(string) string // the framework's path parameters written as {name}
}

func routers() []*Router {
	var found []*Router
	for _, a := range All {
		if r, ok := a.(*Router); ok {
			found = append(found, r)
		}
	}
	return found
}

func (r *Router) creates(f *types.Func) bool {
	return receiverName(f) == "" && contains(r.Create, f.Name())
}

func contains(list []string, name string) bool {
	for _, item := range list {
		if item == name {
			return true
		}
	}
	return false
}

// Visit records what one call registers, if it is a call of this framework.
func (r *Router) Visit(c *Code, call Call) {
	f := call.Callee
	if !inPackages(f, r.Packages) {
		return
	}
	name, args := f.Name(), call.Expr.Args
	var recv expr
	if receiverName(f) == "" {
		if !contains(r.Default, name) {
			return
		}
	} else {
		if !contains(r.Receivers, receiverName(f)) {
			return
		}
		recv = expr{selectorX(call.Expr), call.Info}
	}
	switch {
	case r.ByMethod[name] && len(args) >= 2:
		if method, ok := String(call.Info, args[0]); ok {
			r.register(c, call, recv, strings.ToUpper(method), args[1], args[2:])
		}
	case r.Methods[name] && len(args) >= 2:
		if list, ok := ast.Unparen(args[0]).(*ast.CompositeLit); ok {
			for _, el := range list.Elts {
				if method, ok := String(call.Info, el); ok {
					r.register(c, call, recv, strings.ToUpper(method), args[1], args[2:])
				}
			}
		}
	case len(args) >= 1 && hasVerb(r.Verbs, name):
		r.register(c, call, recv, r.Verbs[name], args[0], args[1:])
	case len(args) >= 1 && hasIndex(r.Nest, name):
		if lit, ok := ast.Unparen(args[len(args)-1]).(*ast.FuncLit); ok {
			path := ""
			if index := r.Nest[name]; index >= 0 {
				path, _ = String(call.Info, args[index])
			}
			c.nests[lit] = nest{recv: recv, path: path}
		}
	case r.Mount[name] && len(args) == 2:
		if path, ok := String(call.Info, args[0]); ok {
			c.mount(recv, path, expr{args[1], call.Info})
		}
	}
}

func hasVerb(verbs map[string]string, name string) bool {
	_, ok := verbs[name]
	return ok
}

func hasIndex(m map[string]int, name string) bool {
	_, ok := m[name]
	return ok
}

// register keeps one route: its method, its path as written, and the calls its handlers make.
func (r *Router) register(c *Code, call Call, recv expr, method string, pathArg ast.Expr, handlers []ast.Expr) {
	path, ok := String(call.Info, pathArg)
	if !ok {
		return // a path worked out at run time is not known
	}
	if r.Pattern != nil {
		written, rest := r.Pattern(path)
		path = rest
		if method == "" {
			method = written
		}
	}
	if method == "" {
		method = "ANY"
	}
	route := Route{Method: method, Fn: call.Fn, Pos: call.Expr.Pos(), End: call.Expr.End(), Handler: -1}
	var from, to token.Pos
	if len(handlers) > 0 {
		from, to = handlers[0].Pos(), handlers[len(handlers)-1].End()
		for _, h := range handlers {
			// A handler value whose type serves HTTP itself, such as &api{} with a ServeHTTP method.
			if t := call.Info.TypeOf(h); t != nil {
				if _, isFunc := t.Underlying().(*types.Signature); !isFunc {
					if m := c.MethodOn(t, "ServeHTTP"); m >= 0 {
						route.Edges = append(route.Edges, Edge{To: m, Line: c.Line(h.Pos()), Kind: "call"})
					}
				}
			}
			if fn := c.FuncOf(call.Info, h); fn >= 0 {
				route.Handler = fn
			}
		}
	}
	c.register(route, path, recv, r.Params, from, to)
}

// RouteVerbs are the method names that register a route in any framework, for reading old code
// without the type checker (regions.go).
func RouteVerbs() map[string]bool {
	verbs := map[string]bool{}
	for _, r := range routers() {
		for name := range r.Verbs {
			verbs[name] = true
		}
		for name := range r.ByMethod {
			verbs[name] = true
		}
	}
	return verbs
}

var colonParam = regexp.MustCompile(`[:*](\w+)`)

// colonParams writes gin's and echo's :id and *path as {id} and {path}.
func colonParams(path string) string {
	return colonParam.ReplaceAllString(path, "{$1}")
}

var braceParam = regexp.MustCompile(`\{(\w+)(?::[^}]*|\.\.\.)?\}`)

// braceParams writes chi's {id:[0-9]+} and net/http's {rest...} as {id} and {rest}.
func braceParams(path string) string {
	return strings.ReplaceAll(braceParam.ReplaceAllString(path, "{$1}"), "{$}", "")
}
