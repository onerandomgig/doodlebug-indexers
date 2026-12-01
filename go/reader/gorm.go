package main

import (
	"go/ast"
	"go/types"
	"reflect"
	"sort"
	"strings"
	"unicode"

	"golang.org/x/tools/go/types/typeutil"

	"codeatlas/goindexer/frameworks"
)

// GORM: a struct is a model when it embeds gorm.Model, has a `gorm:"..."` tag, or is what a GORM call
// is given. Its table is what its TableName() method returns, else its name in snake case, plural, as
// GORM's default naming does (UserModel is user_models). A call such as db.Find(&users) or
// db.Model(&User{}).Where(...).Count(&n) reads that table; Create, Save, Update(s) and Delete write it.

var gormPackages = []string{"gorm.io/gorm", "github.com/jinzhu/gorm"}

var gormModes = map[string]string{
	"Find": "r", "First": "r", "Last": "r", "Take": "r", "Scan": "r", "Count": "r", "Pluck": "r",
	"Row": "r", "Rows": "r", "FirstOrInit": "r", "FindInBatches": "r",
	"Create": "w", "CreateInBatches": "w", "Save": "w", "Update": "w", "Updates": "w", "UpdateColumn": "w",
	"UpdateColumns": "w", "Delete": "w", "FirstOrCreate": "w",
}

// A GORM call that touches a model's table, or a table it names, before the models are all known.
type gormUse struct {
	fn    int
	line  int
	mode  string
	model *types.TypeName
	table string
}

func isGormDB(f *types.Func) bool {
	return receiverTypeName(f) == "DB" && f.Pkg() != nil && contains(gormPackages, f.Pkg().Path())
}

func contains(list []string, s string) bool {
	for _, item := range list {
		if item == s {
			return true
		}
	}
	return false
}

func (r *Reader) gormCall(fid int, call *ast.CallExpr, callee *types.Func, info *types.Info, line int) {
	if !isGormDB(callee) {
		return
	}
	if callee.Name() == "AutoMigrate" {
		for _, arg := range call.Args {
			if model := r.modelType(info.TypeOf(arg)); model != nil {
				r.gorm = append(r.gorm, gormUse{fn: -1, model: model})
			}
		}
		return
	}
	mode, ok := gormModes[callee.Name()]
	if !ok {
		return
	}
	use := gormUse{fn: fid, line: line, mode: mode}
	for _, arg := range call.Args {
		if use.model = r.modelType(info.TypeOf(arg)); use.model != nil {
			break
		}
	}
	// Else the table named earlier in the chain: db.Model(&User{}).Where(...).Update(...), db.Table("users").
	for x := selectorOf(call); use.model == nil && use.table == "" && x != nil; x = selectorOf(x) {
		f, ok := typeutil.Callee(info, x).(*types.Func)
		if !ok || !isGormDB(f) {
			break
		}
		switch f.Name() {
		case "Model":
			if len(x.Args) == 1 {
				use.model = r.modelType(info.TypeOf(x.Args[0]))
			}
		case "Table":
			if len(x.Args) >= 1 {
				use.table, _ = frameworks.String(info, x.Args[0])
			}
		}
	}
	if use.model != nil || use.table != "" {
		r.gorm = append(r.gorm, use)
	}
}

// selectorOf is the call a method is called on, as db.Where(...) in db.Where(...).First(&u).
func selectorOf(call *ast.CallExpr) *ast.CallExpr {
	if sel, ok := ast.Unparen(call.Fun).(*ast.SelectorExpr); ok {
		inner, _ := ast.Unparen(sel.X).(*ast.CallExpr)
		return inner
	}
	return nil
}

// modelType is the repository's struct a value is, through pointers and slices: *[]User is User.
func (r *Reader) modelType(t types.Type) *types.TypeName {
	for t != nil {
		switch u := t.(type) {
		case *types.Pointer:
			t = u.Elem()
		case *types.Slice:
			t = u.Elem()
		case *types.Named:
			if _, ok := u.Underlying().(*types.Struct); ok {
				if _, recorded := r.named[u.Obj()]; recorded {
					return u.Obj()
				}
			}
			return nil
		default:
			return nil
		}
	}
	return nil
}

// gormTables makes each model's table and gives each function the tables its GORM calls touch.
func (r *Reader) gormTables() {
	models := map[*types.TypeName]bool{}
	for _, use := range r.gorm {
		if use.model != nil {
			models[use.model] = true
		}
	}
	for tn := range r.named {
		if r.taggedForGorm(tn) {
			models[tn] = true
		}
	}
	if len(models) == 0 {
		return
	}
	names := map[*types.TypeName]string{}
	for tn := range models {
		names[tn] = r.tableName(tn)
	}
	var ordered []*types.TypeName
	for tn := range models {
		ordered = append(ordered, tn)
	}
	sort.Slice(ordered, func(a, b int) bool { return r.named[ordered[a]] < r.named[ordered[b]] })
	refs, seen := map[string][][]any{}, map[relation]bool{}
	for _, tn := range ordered {
		st := tn.Type().Underlying().(*types.Struct)
		var columns []Column
		r.columns(st, "", &columns)
		for _, ref := range r.relations(tn, st, names) {
			// A has-many on one side and a belongs-to on the other are one foreign key.
			if !seen[ref] {
				seen[ref] = true
				refs[ref.from] = append(refs[ref.from], []any{[]string{ref.column}, ref.to, []string{ref.key}})
			}
		}
		file := r.facts.Files[r.facts.Types[r.named[tn]].File].Path
		r.facts.Tables = append(r.facts.Tables, Table{Name: names[tn], Columns: columns, Migration: file})
	}
	for i := range r.facts.Tables {
		r.facts.Tables[i].Refs = refs[r.facts.Tables[i].Name]
		if r.facts.Tables[i].Refs == nil {
			r.facts.Tables[i].Refs = [][]any{}
		}
	}
	for _, use := range r.gorm {
		if use.fn < 0 {
			continue
		}
		table := use.table
		if use.model != nil {
			table = names[use.model]
		}
		f := r.facts.Functions[use.fn]
		f.ModelAccess = keepAccess(f.ModelAccess, Access{Table: table, Mode: use.mode, Line: use.line})
	}
}

// keepAccess adds a use of a table, a write winning over a read.
func keepAccess(found []Access, use Access) []Access {
	for i, a := range found {
		if a.Table == use.Table {
			if use.Mode == "w" && a.Mode == "r" {
				found[i] = use
			}
			return found
		}
	}
	return append(found, use)
}

// taggedForGorm is true for a struct that embeds gorm.Model or tags a field for GORM.
func (r *Reader) taggedForGorm(tn *types.TypeName) bool {
	st, ok := tn.Type().Underlying().(*types.Struct)
	if !ok {
		return false
	}
	for i := 0; i < st.NumFields(); i++ {
		if _, tagged := reflect.StructTag(st.Tag(i)).Lookup("gorm"); tagged {
			return true
		}
		if n, ok := st.Field(i).Type().(*types.Named); ok && st.Field(i).Anonymous() && n.Obj().Name() == "Model" &&
			n.Obj().Pkg() != nil && contains(gormPackages, n.Obj().Pkg().Path()) {
			return true
		}
	}
	return false
}

// tableName is what the model's TableName() returns, when it returns a constant, else GORM's default.
func (r *Reader) tableName(tn *types.TypeName) string {
	found, _, _ := types.LookupFieldOrMethod(types.NewPointer(tn.Type()), true, tn.Pkg(), "TableName")
	if m, ok := found.(*types.Func); ok {
		if d, ok := r.decls[r.funcOf(m)]; ok {
			if name := returnedString(d); name != "" {
				return name
			}
		}
	}
	return plural(snake(tn.Name()))
}

func returnedString(d declared) string {
	body, ok := d.body.(*ast.BlockStmt)
	if !ok || len(body.List) != 1 {
		return ""
	}
	ret, ok := body.List[0].(*ast.ReturnStmt)
	if !ok || len(ret.Results) != 1 {
		return ""
	}
	name, _ := frameworks.String(d.info, ret.Results[0])
	return name
}

// gormTag reads `gorm:"column:email;not null"` as {"column": "email", "not null": ""}, keys in lower case.
func gormTag(tag string) map[string]string {
	found := map[string]string{}
	for _, part := range strings.Split(reflect.StructTag(tag).Get("gorm"), ";") {
		key, value, _ := strings.Cut(strings.TrimSpace(part), ":")
		if key != "" {
			found[strings.ToLower(key)] = value
		}
	}
	return found
}

// columns are a struct's fields as columns, with embedded structs (gorm.Model among them) flattened in.
func (r *Reader) columns(st *types.Struct, prefix string, columns *[]Column) {
	for i := 0; i < st.NumFields(); i++ {
		field, tag := st.Field(i), gormTag(st.Tag(i))
		if !field.Exported() || tag["-"] != "" || hasKey(tag, "-") {
			continue
		}
		ft := field.Type()
		if inner, ok := ft.Underlying().(*types.Struct); ok && (field.Anonymous() || hasKey(tag, "embedded")) {
			r.columns(inner, prefix+tag["embeddedprefix"], columns)
			continue
		}
		if r.modelType(ft) != nil || isStructSlice(ft) {
			continue // a relation, not a column of this table
		}
		name := tag["column"]
		if name == "" {
			name = snake(field.Name())
		}
		key := hasKey(tag, "primarykey") || hasKey(tag, "primary_key") || field.Name() == "ID"
		*columns = append(*columns, Column{Name: prefix + name, Type: types.TypeString(ft, relativeTo(field.Pkg())),
			Key: key, Required: key || hasKey(tag, "not null")})
	}
}

func hasKey(tag map[string]string, key string) bool {
	_, ok := tag[key]
	return ok
}

func isStructSlice(t types.Type) bool {
	s, ok := t.(*types.Slice)
	if !ok {
		return false
	}
	elem := s.Elem()
	if p, ok := elem.(*types.Pointer); ok {
		elem = p.Elem()
	}
	_, isStruct := elem.Underlying().(*types.Struct)
	return isStruct
}

type relation struct {
	from, column, to, key string
}

// relations are a model's foreign keys: Author User with AuthorID beside it is author_id -> users.id
// on this table, and Articles []Article is user_id -> this table on articles when Article has a UserID.
func (r *Reader) relations(tn *types.TypeName, st *types.Struct, names map[*types.TypeName]string) []relation {
	var found []relation
	own := names[tn]
	for i := 0; i < st.NumFields(); i++ {
		field, tag := st.Field(i), gormTag(st.Tag(i))
		other := r.modelType(field.Type())
		if other == nil || names[other] == "" || hasKey(tag, "many2many") {
			continue
		}
		key := "id"
		if tag["references"] != "" {
			key = snake(tag["references"])
		}
		if _, many := field.Type().(*types.Slice); many {
			fk := tag["foreignkey"]
			if fk == "" {
				fk = tn.Name() + "ID"
			}
			if hasField(other, fk) {
				found = append(found, relation{from: names[other], column: snake(fk), to: own, key: key})
			}
			continue
		}
		fk := tag["foreignkey"]
		if fk == "" {
			fk = field.Name() + "ID"
		}
		if hasField(tn, fk) {
			found = append(found, relation{from: own, column: snake(fk), to: names[other], key: key})
		}
	}
	return found
}

func hasField(tn *types.TypeName, name string) bool {
	found, _, _ := types.LookupFieldOrMethod(tn.Type(), true, tn.Pkg(), name)
	_, ok := found.(*types.Var)
	return ok
}

// snake is GORM's column naming: UserID is user_id, HTTPServer is http_server, CreatedAt is created_at.
func snake(name string) string {
	runes := []rune(name)
	var out []rune
	for i, c := range runes {
		if unicode.IsUpper(c) && i > 0 {
			prevLower := unicode.IsLower(runes[i-1]) || unicode.IsDigit(runes[i-1])
			nextLower := i+1 < len(runes) && unicode.IsLower(runes[i+1])
			if prevLower || nextLower && unicode.IsUpper(runes[i-1]) {
				out = append(out, '_')
			}
		}
		out = append(out, unicode.ToLower(c))
	}
	return string(out)
}

var irregular = map[string]string{"person": "people", "man": "men", "woman": "women", "child": "children",
	"mouse": "mice", "datum": "data", "info": "info", "news": "news", "series": "series", "equipment": "equipment"}

// plural is English plural of a snake-case name's last word, as GORM's inflection makes it for a table.
func plural(name string) string {
	head, last := "", name
	if cut := strings.LastIndex(name, "_"); cut >= 0 {
		head, last = name[:cut+1], name[cut+1:]
	}
	switch {
	case irregular[last] != "":
		last = irregular[last]
	case strings.HasSuffix(last, "s") || strings.HasSuffix(last, "x") || strings.HasSuffix(last, "z") ||
		strings.HasSuffix(last, "ch") || strings.HasSuffix(last, "sh"):
		last += "es"
	case strings.HasSuffix(last, "y") && len(last) > 1 && !strings.ContainsRune("aeiou", rune(last[len(last)-2])):
		last = last[:len(last)-1] + "ies"
	default:
		last += "s"
	}
	return head + last
}
