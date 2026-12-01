package main

import (
	"go/ast"
	"go/token"
	"go/types"
	"sort"

	"golang.org/x/tools/go/callgraph/cha"
	"golang.org/x/tools/go/callgraph/vta"
	"golang.org/x/tools/go/packages"
	"golang.org/x/tools/go/ssa"
	"golang.org/x/tools/go/ssa/ssautil"
)

// The most functions one call of a function value is said to run. Beyond that the call graph is
// only saying the value could be anything of its type.
const mostHeld = 3

// callGraph builds the module's SSA form and its call graph by variable type analysis (VTA, seeded
// with class hierarchy analysis), for what the syntax alone cannot say:
//   - which functions a call of a function value runs, such as a handler kept in a struct field;
//   - which functions outside the repository a call of the repository's own interface runs, such as
//     sqlc's DBTX.QueryContext, which runs database/sql's, so the call reaches the database.
func (r *Reader) callGraph(pkgs []*packages.Package) {
	defer func() {
		if failed := recover(); failed != nil {
			r.problem("the call graph could not be built (%v); calls through function values are left out", failed)
		}
	}()
	prog, _ := ssautil.Packages(pkgs, ssa.InstantiateGenerics)
	prog.Build()
	graph := vta.CallGraph(ssautil.AllFunctions(prog), cha.CallGraph(prog))
	// The graph is a map: what it says is gathered first and added in the order of the code.
	var outside []externalSite
	callers := map[token.Pos]int{}
	held := map[token.Pos]map[int]bool{}
	for fn, node := range graph.Nodes {
		caller := r.ssaFunc(fn)
		if caller < 0 || node == nil {
			continue
		}
		for _, edge := range node.Out {
			if edge.Site == nil || edge.Callee == nil || edge.Callee.Func == nil {
				continue
			}
			common := edge.Site.Common()
			target := r.ssaFunc(edge.Callee.Func)
			switch {
			case common.IsInvoke():
				obj, _ := edge.Callee.Func.Object().(*types.Func)
				if target < 0 && obj != nil && r.funcOf(common.Method) >= 0 {
					line := r.position(common.Pos()).Line
					callers[common.Pos()] = caller
					outside = append(outside, externalSite{common.Pos(), External{Name: qualifiedName(obj.Origin()), Line: line, Kind: "call"}})
				}
			case common.StaticCallee() == nil && target >= 0 && r.dynamic[common.Pos()] == caller:
				if held[common.Pos()] == nil {
					held[common.Pos()] = map[int]bool{}
				}
				held[common.Pos()][target] = true
			}
		}
	}
	sort.Slice(outside, func(a, b int) bool {
		return outside[a].pos < outside[b].pos || outside[a].pos == outside[b].pos && outside[a].call.Name < outside[b].call.Name
	})
	for _, s := range outside {
		r.addExternal(callers[s.pos], s.pos, s.call)
	}
	var positions []token.Pos
	for pos := range held {
		positions = append(positions, pos)
	}
	sort.Slice(positions, func(a, b int) bool { return positions[a] < positions[b] })
	for _, pos := range positions {
		if len(held[pos]) > mostHeld {
			continue
		}
		var targets []int
		for target := range held[pos] {
			targets = append(targets, target)
		}
		sort.Ints(targets)
		for _, target := range targets {
			r.addSite(r.dynamic[pos], pos, Edge{To: target, Line: r.position(pos).Line, Kind: "held"})
		}
	}
}

// ssaFunc is the recorded function an SSA function was built from, or -1.
func (r *Reader) ssaFunc(fn *ssa.Function) int {
	if fn.Origin() != nil {
		fn = fn.Origin()
	}
	switch syntax := fn.Syntax().(type) {
	case *ast.FuncLit:
		return r.litOf(syntax)
	case *ast.FuncDecl:
		if obj, ok := fn.Object().(*types.Func); ok {
			if fid, ok := r.funcs[obj]; ok {
				return fid
			}
		}
	}
	return -1
}

// implementations gives each method of an interface the repository declares the methods that implement
// it, from the types of the same module whose method sets satisfy the interface. A type lists the
// interfaces it implements, and the structs it embeds, as its supertypes.
func (r *Reader) implementations(files []recordedFile) {
	var interfaces, concrete []*types.TypeName
	seen := map[*types.Info]bool{}
	for _, f := range files {
		if seen[f.pkg.TypesInfo] {
			continue
		}
		seen[f.pkg.TypesInfo] = true
		for _, obj := range f.pkg.TypesInfo.Defs {
			tn, ok := obj.(*types.TypeName)
			if !ok || tn.IsAlias() {
				continue
			}
			if _, recorded := r.named[tn]; !recorded {
				continue
			}
			if n, ok := tn.Type().(*types.Named); ok && n.TypeParams().Len() > 0 {
				continue // a generic type implements an interface only once instantiated
			}
			if _, ok := tn.Type().Underlying().(*types.Interface); ok {
				interfaces = append(interfaces, tn)
			} else {
				concrete = append(concrete, tn)
			}
		}
	}
	// Defs is a map: put the types in the order they were recorded, so every build is the same.
	sort.Slice(interfaces, func(a, b int) bool { return r.named[interfaces[a]] < r.named[interfaces[b]] })
	sort.Slice(concrete, func(a, b int) bool { return r.named[concrete[a]] < r.named[concrete[b]] })
	for _, t := range concrete {
		r.embedded(t)
		for _, i := range interfaces {
			iface := i.Type().Underlying().(*types.Interface)
			if iface.NumMethods() == 0 {
				continue
			}
			var implementing types.Type
			if types.Implements(t.Type(), iface) {
				implementing = t.Type()
			} else if types.Implements(types.NewPointer(t.Type()), iface) {
				implementing = types.NewPointer(t.Type())
			} else {
				continue
			}
			own := &r.facts.Types[r.named[t]]
			own.Supers = append(own.Supers, i.Pkg().Path()+"."+i.Name())
			for m := 0; m < iface.NumMethods(); m++ {
				method := iface.Method(m)
				abstract := r.funcOf(method)
				found, _, _ := types.LookupFieldOrMethod(implementing, true, method.Pkg(), method.Name())
				concrete, ok := found.(*types.Func)
				if abstract < 0 || !ok {
					continue
				}
				if fid := r.funcOf(concrete); fid >= 0 && fid != abstract {
					f := r.facts.Functions[abstract]
					if !containsInt(f.Implementations, fid) {
						f.Implementations = append(f.Implementations, fid)
					}
				}
			}
		}
	}
}

// embedded adds the repository's structs a struct embeds to its supertypes.
func (r *Reader) embedded(t *types.TypeName) {
	st, ok := t.Type().Underlying().(*types.Struct)
	if !ok {
		return
	}
	for i := 0; i < st.NumFields(); i++ {
		field := st.Field(i)
		if !field.Anonymous() {
			continue
		}
		ft := field.Type()
		if p, ok := ft.(*types.Pointer); ok {
			ft = p.Elem()
		}
		if n, ok := ft.(*types.Named); ok {
			if _, recorded := r.named[n.Obj()]; recorded {
				own := &r.facts.Types[r.named[t]]
				own.Supers = append(own.Supers, n.Obj().Pkg().Path()+"."+n.Obj().Name())
			}
		}
	}
}

func containsInt(list []int, n int) bool {
	for _, item := range list {
		if item == n {
			return true
		}
	}
	return false
}
