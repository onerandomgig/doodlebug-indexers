package main

import (
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"os"
	"path/filepath"
	"sort"

	"golang.org/x/tools/go/packages"

	"codeatlas/goindexer/frameworks"
)

// A Request is what indexer.py asks for: the modules to load, and the files whose code is recorded.
type Request struct {
	Root    string   `json:"root"`
	Out     string   `json:"out"`
	Modules []string `json:"modules"` // folders holding a go.mod, relative to Root
	Files   []string `json:"files"`   // .go files to record, relative to Root
}

// Reader keeps what has been read so far, across every module of the repository.
type Reader struct {
	root   string
	fset   *token.FileSet
	record map[string]bool // absolute paths of the files to record
	facts  Facts

	files     map[string]int          // absolute path -> file
	funcs     map[*types.Func]int     // a declared function or method -> its record
	byKey     map[string]int          // a function's key -> its record, for calls between modules
	lits      map[*ast.FuncLit]int    // a function literal -> its record
	named     map[*types.TypeName]int // a declared type -> its record
	names     []string                // each function's qualified name, without its parameters
	decls     map[int]declared        // each declared function's syntax, for reading its body again
	sites     map[int][]site          // each function's calls and references, by position
	externals map[int][]externalSite  // each function's calls out of the repository, by position
	scheduler map[token.Pos]bool      // functions handed to a scheduler, where they are handed
	closure   map[int]int             // how many function literals each function has, to name the next
	dynamic   map[token.Pos]int       // calls of a function value the checker cannot name -> the caller
	handed    []handed
	gorm      []gormUse
	code      *frameworks.Code // the module being read
}

type declared struct {
	body ast.Node
	info *types.Info
}

// A call or reference a function makes, where it makes it.
type site struct {
	pos  token.Pos
	edge Edge
}

type externalSite struct {
	pos  token.Pos
	call External
}

// A function passed to a call, to be run by whoever receives it, unless that is a scheduler.
type handed struct {
	fn  int
	pos token.Pos
	at  Handed
}

func newReader(root string, files []string) *Reader {
	r := &Reader{root: root, fset: token.NewFileSet(), record: map[string]bool{}, files: map[string]int{},
		funcs: map[*types.Func]int{}, byKey: map[string]int{}, lits: map[*ast.FuncLit]int{},
		named: map[*types.TypeName]int{}, decls: map[int]declared{}, sites: map[int][]site{},
		closure: map[int]int{}, dynamic: map[token.Pos]int{}, externals: map[int][]externalSite{},
		scheduler: map[token.Pos]bool{}}
	for _, f := range files {
		r.record[filepath.Join(root, f)] = true
	}
	r.facts = Facts{Files: []File{}, Types: []Type{}, Functions: []*Func{}, Routes: []Route{}, Tables: []Table{},
		Problems: []string{}}
	return r
}

// The packages of a module, with their syntax and types. Dependencies are read from export data.
const loadMode = packages.NeedName | packages.NeedFiles | packages.NeedCompiledGoFiles | packages.NeedImports |
	packages.NeedTypes | packages.NeedTypesSizes | packages.NeedSyntax | packages.NeedTypesInfo | packages.NeedModule

func (r *Reader) readModule(dir string) {
	fmt.Fprintf(os.Stderr, "Reading module %s\n", dir)
	cfg := &packages.Config{Mode: loadMode, Dir: filepath.Join(r.root, dir), Fset: r.fset, Tests: false}
	pkgs, err := packages.Load(cfg, "./...")
	if err != nil {
		r.problem("module %s could not be loaded: %v", dir, err)
		return
	}
	broken := 0
	packages.Visit(pkgs, nil, func(p *packages.Package) { broken += len(p.Errors) })
	if broken > 0 {
		r.problem("module %s: %d errors while loading or type checking; calls there may be missing", dir, broken)
	}
	r.code = frameworks.NewCode(r.fset)
	r.code.FuncOfObj = func(f *types.Func) int { return r.funcOf(f) }
	r.code.FuncOfLit = func(l *ast.FuncLit) int { return r.litOf(l) }
	r.code.EdgesIn = r.edgesIn
	r.code.MethodOn = r.methodOn
	var recorded []recordedFile
	for _, p := range pkgs {
		if p.TypesInfo == nil {
			continue
		}
		for _, file := range p.Syntax {
			r.code.Collect(file, p.TypesInfo)
			path := r.fset.File(file.Pos()).Name()
			if r.record[path] {
				recorded = append(recorded, recordedFile{p, file, r.addFile(path, p)})
			}
		}
	}
	for _, f := range recorded {
		r.declareTypes(f)
	}
	for _, f := range recorded {
		r.declareFunctions(f)
	}
	for _, f := range recorded {
		r.walkFile(f)
	}
	r.callGraph(pkgs)
	r.implementations(recorded)
	r.code.Finish()
	r.keepRoutes()
	for fid := range r.code.Scheduled {
		r.facts.Functions[fid].Repeats = true
	}
	for pos := range r.code.Scheduler {
		r.scheduler[pos] = true
	}
}

type recordedFile struct {
	pkg   *packages.Package
	ast   *ast.File
	index int
}

func (r *Reader) addFile(path string, p *packages.Package) int {
	rel, _ := filepath.Rel(r.root, path)
	r.facts.Files = append(r.facts.Files, File{Path: filepath.ToSlash(rel), Package: p.PkgPath, Name: p.Name})
	r.files[path] = len(r.facts.Files) - 1
	return len(r.facts.Files) - 1
}

func (r *Reader) problem(format string, args ...any) {
	said := fmt.Sprintf(format, args...)
	fmt.Fprintln(os.Stderr, said)
	r.facts.Problems = append(r.facts.Problems, said)
}

// funcOf is the record of a declared function, also when another module declared it.
func (r *Reader) funcOf(f *types.Func) int {
	if f == nil {
		return -1
	}
	f = f.Origin()
	if fid, ok := r.funcs[f]; ok {
		return fid
	}
	if fid, ok := r.byKey[funcKey(f)]; ok {
		return fid
	}
	return -1
}

func (r *Reader) litOf(l *ast.FuncLit) int {
	if fid, ok := r.lits[l]; ok {
		return fid
	}
	return -1
}

// edgesIn are the calls and references a function makes between two positions. A function literal
// written there is one the receiver runs: a call of it.
func (r *Reader) edgesIn(fn int, from, to token.Pos) []Edge {
	var found []Edge
	for _, s := range r.sites[fn] {
		if from <= s.pos && s.pos <= to {
			edge := s.edge
			if out := r.facts.Functions[edge.To].Outer; out != nil && *out == fn && edge.Kind == "reference" {
				edge.Kind = "call"
			}
			found = append(found, edge)
		}
	}
	return found
}

// methodOn is the recorded method a value of type t runs by this name, or -1.
func (r *Reader) methodOn(t types.Type, name string) int {
	found, _, _ := types.LookupFieldOrMethod(t, true, nil, name)
	if m, ok := found.(*types.Func); ok {
		return r.funcOf(m)
	}
	return -1
}

func (r *Reader) position(pos token.Pos) token.Position {
	return r.fset.Position(pos)
}

// keepRoutes writes the routes the adapters found as facts, with lines and the calls out of the
// repository their handlers make.
func (r *Reader) keepRoutes() {
	for _, route := range r.code.Routes {
		holder := r.facts.Functions[route.Fn]
		kept := Route{Method: route.Method, Path: route.Path, Fn: route.Fn, File: holder.File, Edges: route.Edges,
			External: []External{}, Handler: route.Handler}
		if route.Handler == route.Fn { // a gRPC method: the handler is the whole function
			kept.Line, kept.EndLine = holder.Line, holder.EndLine
		} else {
			kept.Line, kept.EndLine = r.position(route.Pos).Line, r.position(route.End).Line
			for _, s := range r.externals[route.Fn] {
				if route.Pos <= s.pos && s.pos <= route.End {
					kept.External = append(kept.External, s.call)
				}
			}
		}
		if kept.Edges == nil {
			kept.Edges = []Edge{}
		}
		r.facts.Routes = append(r.facts.Routes, kept)
	}
	sort.SliceStable(r.facts.Routes, func(i, j int) bool {
		a, b := r.facts.Routes[i], r.facts.Routes[j]
		return a.Path < b.Path || a.Path == b.Path && a.Method < b.Method
	})
}

// finish drops what is not handed over after all (a job handed to a scheduler), and adds GORM's tables.
func (r *Reader) finish() {
	for _, h := range r.handed {
		if !r.scheduler[h.pos] {
			f := r.facts.Functions[h.fn]
			f.HandedOver = append(f.HandedOver, h.at)
		}
	}
	r.gormTables()
	for _, f := range r.facts.Functions {
		if f.Calls == nil {
			f.Calls = []Edge{}
		}
		if f.External == nil {
			f.External = []External{}
		}
		if f.Implementations == nil {
			f.Implementations = []int{}
		}
	}
}
