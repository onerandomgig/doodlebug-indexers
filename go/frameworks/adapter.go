// Package frameworks finds the entry points of a Go program: the routes a web framework serves, the
// methods of a registered gRPC service, and jobs on a schedule. Each framework is one file with one
// adapter; All lists them. An adapter only looks at calls the type checker resolved and says what they
// register. Code (code.go) answers what it needs to know about the rest of the program.
package frameworks

import (
	"encoding/json"
	"go/ast"
	"go/token"
	"go/types"
)

// A Call is one call the type checker resolved to a declared function or method.
type Call struct {
	Expr   *ast.CallExpr
	Callee *types.Func
	Info   *types.Info
	Fn     int // the recorded function the call is written in
}

// An Adapter is told about every resolved call in the repository's own code.
type Adapter interface {
	Visit(c *Code, call Call)
}

// All is every adapter the reader runs, in this order.
var All = []Adapter{NetHTTP, Gin, Echo, Chi, GRPC, Cron}

// An Edge is a call from a use case to a recorded function: [function, line, kind] in the facts.
type Edge struct {
	To   int
	Line int
	Kind string
}

// A Route is one operation the program serves. Pos and End are where it is registered (or, for a
// gRPC method, the method itself); Fn is the function that registers it.
type Route struct {
	Method  string
	Path    string
	Fn      int
	Pos     token.Pos
	End     token.Pos
	Edges   []Edge
	Handler int // the function that is the whole handler, when there is one; -1 otherwise
}

// Callee's package path and name, for matching a call against a framework's API.
func packageOf(f *types.Func) string {
	if f.Pkg() == nil {
		return ""
	}
	return f.Pkg().Path()
}

// inPackages says whether the function belongs to one of these packages, or to a package under one
// (github.com/go-chi/chi/v5 is under github.com/go-chi/chi).
func inPackages(f *types.Func, packages []string) bool {
	path := packageOf(f)
	for _, p := range packages {
		if path == p || len(path) > len(p) && path[:len(p)+1] == p+"/" {
			return true
		}
	}
	return false
}

// receiverName is the name of a method's receiver type, without the pointer: "Engine" for (*gin.Engine).GET.
func receiverName(f *types.Func) string {
	sig, ok := f.Type().(*types.Signature)
	if !ok || sig.Recv() == nil {
		return ""
	}
	t := sig.Recv().Type()
	if p, ok := t.(*types.Pointer); ok {
		t = p.Elem()
	}
	if n, ok := t.(*types.Named); ok {
		return n.Obj().Name()
	}
	return ""
}

// An edge is written as [function, line, kind].
func (e Edge) MarshalJSON() ([]byte, error) {
	return json.Marshal([]any{e.To, e.Line, e.Kind})
}
