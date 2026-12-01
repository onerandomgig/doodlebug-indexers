package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/scanner"
	"go/token"
	"go/types"
	"os"
	"strconv"
	"strings"

	"codeatlas/goindexer/frameworks"
)

// Regions answers code_regions for atlas/changes.py: where one file's functions and route handlers
// are, from its text alone, as it is today or was before a commit. Functions are named as the index
// names them: methods by their receiver's type, function literals func1, func2... inside their function.

type regionFunc struct {
	Name  string   `json:"name"`
	Owner *string  `json:"owner"`
	Outer *string  `json:"outer"`
	Types []string `json:"types"`
	First int      `json:"first"`
	Last  int      `json:"last"`
}

type regionHandler struct {
	Method   string `json:"method"`
	Path     string `json:"path"`
	Function string `json:"function"`
	First    int    `json:"first"`
	Last     int    `json:"last"`
}

type fileRegions struct {
	Functions []regionFunc    `json:"functions"`
	Handlers  []regionHandler `json:"handlers"`
	Quiet     []int           `json:"quiet"`
}

type regionRequest struct {
	Path string `json:"path"`
	Text string `json:"text"`
}

// serveRegions reads one request per line on standard input and answers each on one line.
func serveRegions() {
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 1<<20), 1<<30)
	out := json.NewEncoder(os.Stdout)
	for in.Scan() {
		var request regionRequest
		if err := json.Unmarshal(in.Bytes(), &request); err != nil {
			fmt.Println("null")
			continue
		}
		out.Encode(readRegions(request.Path, request.Text))
	}
}

func readRegions(path, text string) fileRegions {
	fset := token.NewFileSet()
	found := fileRegions{Functions: []regionFunc{}, Handlers: []regionHandler{}, Quiet: quietLines(text)}
	file, _ := parser.ParseFile(fset, path, text, parser.SkipObjectResolution)
	if file == nil {
		return found
	}
	line := func(pos token.Pos) int { return fset.Position(pos).Line }
	verbs := frameworks.RouteVerbs()
	var inside func(holder string, body ast.Node)
	inside = func(holder string, body ast.Node) {
		count := 0
		ast.Inspect(body, func(n ast.Node) bool {
			switch n := n.(type) {
			case *ast.FuncLit:
				count++
				name, outer := fmt.Sprintf("func%d", count), holder
				found.Functions = append(found.Functions, regionFunc{Name: name, Outer: &outer,
					Types: writtenTypes(n.Type.Params), First: line(n.Pos()), Last: line(n.End())})
				inside(name, n.Body)
				return false
			case *ast.CallExpr:
				if h, ok := handlerAt(n, verbs); ok {
					h.Function, h.First, h.Last = holder, line(n.Pos()), line(n.End())
					found.Handlers = append(found.Handlers, h)
				}
			}
			return true
		})
	}
	for _, decl := range file.Decls {
		switch decl := decl.(type) {
		case *ast.FuncDecl:
			f := regionFunc{Name: decl.Name.Name, Types: writtenTypes(decl.Type.Params), First: line(decl.Pos()),
				Last: line(decl.End())}
			if decl.Recv != nil && len(decl.Recv.List) > 0 {
				owner := receiverName(decl.Recv.List[0].Type)
				f.Owner = &owner
			}
			found.Functions = append(found.Functions, f)
			if decl.Body != nil {
				inside(decl.Name.Name, decl.Body)
			}
		case *ast.GenDecl:
			for _, spec := range decl.Specs {
				ts, ok := spec.(*ast.TypeSpec)
				if !ok {
					continue
				}
				iface, ok := ts.Type.(*ast.InterfaceType)
				if !ok {
					continue
				}
				for _, field := range iface.Methods.List {
					fn, ok := field.Type.(*ast.FuncType)
					for _, name := range field.Names {
						if ok {
							owner := ts.Name.Name
							found.Functions = append(found.Functions, regionFunc{Name: name.Name, Owner: &owner,
								Types: writtenTypes(fn.Params), First: line(field.Pos()), Last: line(field.End())})
						}
					}
				}
			}
		}
	}
	return found
}

// handlerAt reads a route registration as written: r.GET("/users/:id", h), r.Handle("GET", "/x", h),
// mux.HandleFunc("GET /items/{id}", h). A path held in a constant keeps the constant's name.
func handlerAt(call *ast.CallExpr, verbs map[string]bool) (regionHandler, bool) {
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok || !verbs[sel.Sel.Name] || len(call.Args) < 2 {
		return regionHandler{}, false
	}
	first, ok := written(call.Args[0])
	if !ok {
		return regionHandler{}, false
	}
	if second, ok := written(call.Args[1]); ok && isString(call.Args[1]) {
		return regionHandler{Method: strings.ToUpper(first), Path: second}, true
	}
	return regionHandler{Method: strings.ToUpper(sel.Sel.Name), Path: first}, true
}

func written(e ast.Expr) (string, bool) {
	switch e := e.(type) {
	case *ast.BasicLit:
		if e.Kind == token.STRING {
			value, err := strconv.Unquote(e.Value)
			return value, err == nil
		}
	case *ast.Ident:
		return e.Name, true
	case *ast.SelectorExpr:
		if x, ok := e.X.(*ast.Ident); ok {
			return x.Name + "." + e.Sel.Name, true
		}
	}
	return "", false
}

func isString(e ast.Expr) bool {
	lit, ok := e.(*ast.BasicLit)
	return ok && lit.Kind == token.STRING
}

// writtenTypes are the parameter types' simple names, worked out as atlas/changes.py works them out
// from a function's key: *store.DB is DB, *DB is *DB.
func writtenTypes(params *ast.FieldList) []string {
	found := []string{}
	if params == nil {
		return found
	}
	for _, field := range params.List {
		simple := simpleName(types.ExprString(field.Type))
		for range max(1, len(field.Names)) {
			found = append(found, simple)
		}
	}
	return found
}

func simpleName(written string) string {
	written = strings.TrimRight(strings.SplitN(written, "<", 2)[0], "?")
	return written[strings.LastIndex(written, ".")+1:]
}

func receiverName(e ast.Expr) string {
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
			return t.Name
		default:
			return ""
		}
	}
}

// quietLines are the lines with no code: blank, or only a comment.
func quietLines(text string) []int {
	fset := token.NewFileSet()
	file := fset.AddFile("", -1, len(text))
	var s scanner.Scanner
	s.Init(file, []byte(text), nil, 0)
	code := map[int]bool{}
	for {
		pos, tok, lit := s.Scan()
		if tok == token.EOF {
			break
		}
		if tok == token.SEMICOLON && lit == "\n" {
			continue
		}
		first := fset.Position(pos).Line
		last := first + strings.Count(lit, "\n")
		for l := first; l <= last; l++ {
			code[l] = true
		}
	}
	quiet := []int{}
	for l := 1; l <= strings.Count(text, "\n")+1; l++ {
		if !code[l] {
			quiet = append(quiet, l)
		}
	}
	return quiet
}
