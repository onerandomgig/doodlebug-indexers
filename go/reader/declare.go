package main

import (
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"strings"
)

// declareTypes records each type a file declares at package level: structs, interfaces, and any
// other named type (type Status int).
func (r *Reader) declareTypes(f recordedFile) {
	info := f.pkg.TypesInfo
	for _, decl := range f.ast.Decls {
		gen, ok := decl.(*ast.GenDecl)
		if !ok || gen.Tok != token.TYPE {
			continue
		}
		for _, spec := range gen.Specs {
			ts := spec.(*ast.TypeSpec)
			obj, ok := info.Defs[ts.Name].(*types.TypeName)
			if !ok {
				continue
			}
			kind := "type"
			switch ts.Type.(type) {
			case *ast.StructType:
				kind = "struct"
			case *ast.InterfaceType:
				kind = "interface"
			}
			doc := ts.Doc
			if doc == nil && len(gen.Specs) == 1 {
				doc = gen.Doc
			}
			start, end := r.position(ts.Pos()), r.position(ts.End())
			if len(gen.Specs) == 1 {
				start = r.position(gen.Pos())
			}
			r.facts.Types = append(r.facts.Types, Type{File: f.index, Name: obj.Name(),
				Qualified: f.pkg.PkgPath + "." + obj.Name(), Kind: kind, Supers: []string{}, Doc: docText(doc),
				Line: start.Line, EndLine: end.Line, Start: start.Offset, End: end.Offset})
			r.named[obj] = len(r.facts.Types) - 1
		}
	}
}

// declareFunctions records each function, method, and method of an interface a file declares.
func (r *Reader) declareFunctions(f recordedFile) {
	info := f.pkg.TypesInfo
	for _, decl := range f.ast.Decls {
		switch decl := decl.(type) {
		case *ast.FuncDecl:
			obj, ok := info.Defs[decl.Name].(*types.Func)
			if !ok {
				continue
			}
			var owner *int
			if decl.Recv != nil && len(decl.Recv.List) > 0 {
				if t, ok := r.named[receiverType(decl.Recv.List[0].Type, info)]; ok {
					owner = &t
				}
			}
			fid := r.addFunc(f.index, obj.Name(), qualifiedName(obj), obj.Type().(*types.Signature), owner, nil,
				docText(decl.Doc), decl.Pos(), decl.End())
			r.funcs[obj] = fid
			if decl.Body != nil {
				r.decls[fid] = declared{decl.Body, info}
			}
			// init runs as the program starts, before main, without being called.
			if obj.Name() == "init" && decl.Recv == nil {
				r.facts.Functions[fid].Entry = true
			}
		case *ast.GenDecl:
			r.declareInterfaceMethods(f, decl)
		}
	}
}

// Each method an interface declares is a function with no body, which its implementations override.
func (r *Reader) declareInterfaceMethods(f recordedFile, decl *ast.GenDecl) {
	info := f.pkg.TypesInfo
	for _, spec := range decl.Specs {
		ts, ok := spec.(*ast.TypeSpec)
		if !ok {
			continue
		}
		iface, ok := ts.Type.(*ast.InterfaceType)
		obj, named := info.Defs[ts.Name].(*types.TypeName)
		if !ok || !named {
			continue
		}
		owner := r.named[obj]
		for _, field := range iface.Methods.List {
			for _, name := range field.Names {
				m, ok := info.Defs[name].(*types.Func)
				if !ok {
					continue
				}
				fid := r.addFunc(f.index, m.Name(), qualifiedName(m), m.Type().(*types.Signature), &owner, nil,
					docText(field.Doc), field.Pos(), field.End())
				r.funcs[m] = fid
			}
		}
	}
}

// addFunc records one function. Its key is its qualified name and parameter types, made unique.
func (r *Reader) addFunc(file int, name, qualified string, sig *types.Signature, owner, outer *int, doc string,
	pos, end token.Pos) int {
	key := qualified + "(" + strings.Join(parameterTypes(sig), ",") + ")"
	for n := 2; r.keyTaken(key); n++ {
		key = fmt.Sprintf("%s#%d(%s)", qualified, n, strings.Join(parameterTypes(sig), ","))
	}
	start, stop := r.position(pos), r.position(end)
	r.facts.Functions = append(r.facts.Functions, &Func{File: file, Name: name, Key: key, Owner: owner, Outer: outer,
		Doc: doc, Line: start.Line, EndLine: stop.Line, Start: start.Offset, End: stop.Offset,
		TakesFunction: takesFunction(sig)})
	r.names = append(r.names, qualified)
	fid := len(r.facts.Functions) - 1
	r.byKey[key] = fid
	return fid
}

func (r *Reader) keyTaken(key string) bool {
	_, taken := r.byKey[key]
	return taken
}

// qualifiedName is a function's import path, receiver type and name: example.com/shop/store.DB.Save.
func qualifiedName(f *types.Func) string {
	pkg := ""
	if f.Pkg() != nil {
		pkg = f.Pkg().Path() + "."
	}
	if recv := receiverTypeName(f); recv != "" {
		return pkg + recv + "." + f.Name()
	}
	return pkg + f.Name()
}

// funcKey is how a declared function is named in every module that sees it, to match calls across modules.
func funcKey(f *types.Func) string {
	f = f.Origin()
	return qualifiedName(f) + "(" + strings.Join(parameterTypes(f.Type().(*types.Signature)), ",") + ")"
}

// receiverTypeName is "DB" for a method of DB or *DB, and the interface's name for an interface method.
func receiverTypeName(f *types.Func) string {
	sig, ok := f.Type().(*types.Signature)
	if !ok || sig.Recv() == nil {
		return ""
	}
	t := sig.Recv().Type()
	if p, ok := t.(*types.Pointer); ok {
		t = p.Elem()
	}
	switch t := t.(type) {
	case *types.Named:
		return t.Obj().Name()
	case *types.Alias:
		return t.Obj().Name()
	}
	return ""
}

// parameterTypes are a signature's parameter types as the code writes them: a type of the same package
// by its name (*DB), one of another package with that package's name (*store.DB), a variadic one with "...".
func parameterTypes(sig *types.Signature) []string {
	var found []string
	params := sig.Params()
	for i := 0; i < params.Len(); i++ {
		t := params.At(i).Type()
		var written string
		if sig.Variadic() && i == params.Len()-1 {
			if s, ok := t.(*types.Slice); ok {
				written = "..." + types.TypeString(s.Elem(), relativeTo(params.At(i).Pkg()))
			}
		}
		if written == "" {
			written = types.TypeString(t, relativeTo(params.At(i).Pkg()))
		}
		found = append(found, written)
	}
	return found
}

// relativeTo writes a type of this package unqualified and others by their package's name.
func relativeTo(pkg *types.Package) types.Qualifier {
	return func(other *types.Package) string {
		if pkg != nil && other.Path() == pkg.Path() {
			return ""
		}
		return other.Name()
	}
}

func takesFunction(sig *types.Signature) bool {
	for i := 0; i < sig.Params().Len(); i++ {
		if _, ok := sig.Params().At(i).Type().Underlying().(*types.Signature); ok {
			return true
		}
	}
	return false
}

// receiverType is the declared type a method's receiver names: Store in (s *Store) or (l *List[T]).
func receiverType(e ast.Expr, info *types.Info) *types.TypeName {
	for {
		switch t := e.(type) {
		case *ast.StarExpr:
			e = t.X
		case *ast.ParenExpr:
			e = t.X
		case *ast.IndexExpr:
			e = t.X
		case *ast.IndexListExpr:
			e = t.X
		case *ast.Ident:
			obj, _ := info.Uses[t].(*types.TypeName)
			return obj
		default:
			return nil
		}
	}
}

func docText(group *ast.CommentGroup) string {
	if group == nil {
		return ""
	}
	return strings.TrimSpace(group.Text())
}
