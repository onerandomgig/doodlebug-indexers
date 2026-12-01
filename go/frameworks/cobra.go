package frameworks

import (
	"go/ast"
	"go/constant"
	"go/types"
	"strings"
)

// Cobra finds the commands of a command-line program: `&cobra.Command{Use: "run MODEL", RunE: RunHandler}`.
// Each command with something to run is a use case with the method COMMAND and its name as the path, whose
// handler is the whole of it, as a gRPC method is. It is a literal, not a call, so the reader hands every
// composite literal here, in function bodies and at package level alike.
func Cobra(c *Code, info *types.Info, lit *ast.CompositeLit) {
	if !isCobraCommand(info.TypeOf(lit)) {
		return
	}
	use, handler := "", -1
	for _, element := range lit.Elts {
		field, ok := element.(*ast.KeyValueExpr)
		if !ok {
			continue
		}
		key, ok := field.Key.(*ast.Ident)
		if !ok {
			continue
		}
		switch key.Name {
		case "Use":
			if tv, ok := info.Types[field.Value]; ok && tv.Value != nil && tv.Value.Kind() == constant.String {
				use = constant.StringVal(tv.Value)
			}
		case "RunE", "Run":
			if fid := c.FuncOf(info, field.Value); fid >= 0 {
				handler = fid
			}
		}
	}
	name := strings.Fields(use)
	if handler < 0 || len(name) == 0 {
		return // a group of commands, with nothing of its own to run
	}
	c.Routes = append(c.Routes, Route{Method: "COMMAND", Path: name[0], Fn: handler, Pos: lit.Pos(), End: lit.End(),
		Edges: []Edge{{To: handler, Line: c.Line(lit.Pos()), Kind: "call"}}, Handler: handler})
}

// isCobraCommand is true for cobra.Command and *cobra.Command.
func isCobraCommand(t types.Type) bool {
	if p, ok := t.(*types.Pointer); ok {
		t = p.Elem()
	}
	n, ok := t.(*types.Named)
	return ok && n.Obj().Name() == "Command" && n.Obj().Pkg() != nil && n.Obj().Pkg().Path() == "github.com/spf13/cobra"
}
