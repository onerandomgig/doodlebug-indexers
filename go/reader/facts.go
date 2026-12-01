package main

import (
	"encoding/json"

	"codeatlas/goindexer/frameworks"
)

// What the reader writes for indexer.py: files, types, functions, routes and GORM tables, with
// positions as byte offsets into each file (indexer.py turns them into characters).
type Facts struct {
	Files     []File   `json:"files"`
	Types     []Type   `json:"types"`
	Functions []*Func  `json:"functions"`
	Routes    []Route  `json:"routes"`
	Tables    []Table  `json:"tables"`
	Problems  []string `json:"problems"`
}

type File struct {
	Path    string `json:"path"`
	Package string `json:"package"` // the import path
	Name    string `json:"name"`    // the package clause
}

type Type struct {
	File      int      `json:"file"`
	Name      string   `json:"name"`
	Qualified string   `json:"qualified"`
	Kind      string   `json:"kind"` // struct, interface, or type for any other named type
	Parent    *int     `json:"parent"`
	Supers    []string `json:"supers"`
	Doc       string   `json:"doc"`
	Line      int      `json:"line"`
	EndLine   int      `json:"endLine"`
	Start     int      `json:"start"`
	End       int      `json:"end"`
}

type Func struct {
	File            int        `json:"file"`
	Name            string     `json:"name"`
	Key             string     `json:"key"`
	Owner           *int       `json:"owner"`
	Outer           *int       `json:"outer"`
	Doc             string     `json:"doc"`
	Line            int        `json:"line"`
	EndLine         int        `json:"endLine"`
	Start           int        `json:"start"`
	End             int        `json:"end"`
	TakesFunction   bool       `json:"takesFunction"`
	Calls           []Edge     `json:"calls"`
	External        []External `json:"external"`
	Implementations []int      `json:"implementations"`
	HandedOver      []Handed   `json:"handedOver,omitempty"`
	Repeats         bool       `json:"repeats,omitempty"`
	Entry           bool       `json:"entry,omitempty"`
	SQL             []SQL      `json:"sql,omitempty"`
	ModelAccess     []Access   `json:"modelAccess,omitempty"`
}

type Route struct {
	Method   string     `json:"method"`
	Path     string     `json:"path"`
	Fn       int        `json:"fn"`
	File     int        `json:"file"`
	Line     int        `json:"line"`
	EndLine  int        `json:"endLine"`
	Edges    []Edge     `json:"edges"`
	External []External `json:"external"`
	Handler  int        `json:"handler"`
}

// A table a GORM model is, with its columns and foreign keys, as atlas/domain.py keeps tables.
type Table struct {
	Name      string   `json:"name"`
	Columns   []Column `json:"columns"`
	Refs      [][]any  `json:"refs"`
	Migration string   `json:"migration"`
}

type Column struct {
	Name     string `json:"name"`
	Type     string `json:"type"`
	Key      bool   `json:"key"`
	Required bool   `json:"required"`
}

// Edge is [function, line, kind].
type Edge = frameworks.Edge

// External is a call out of the repository: [qualified name, line, kind].
type External struct {
	Name string
	Line int
	Kind string
}

// Handed is a function handed to someone else to run later: [line, name].
type Handed struct {
	Line int
	Name string
}

// SQL is a string constant that reads as SQL, used on a line: [text, line].
type SQL struct {
	Text string
	Line int
}

// Access is a table a function reads or writes through GORM: [table, "r" or "w", line].
type Access struct {
	Table string
	Mode  string
	Line  int
}

func (e External) MarshalJSON() ([]byte, error) { return json.Marshal([]any{e.Name, e.Line, e.Kind}) }
func (h Handed) MarshalJSON() ([]byte, error)   { return json.Marshal([]any{h.Line, h.Name}) }
func (s SQL) MarshalJSON() ([]byte, error)      { return json.Marshal([]any{s.Text, s.Line}) }
func (a Access) MarshalJSON() ([]byte, error)   { return json.Marshal([]any{a.Table, a.Mode, a.Line}) }
