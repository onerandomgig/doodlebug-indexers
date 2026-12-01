// The Go indexer's reader. indexer.py runs it two ways:
//
//	reader <request.json>   load each module with go/packages, read the repository's code with the type
//	                        checker, and write the facts to the request's `out` file
//	reader regions          answer code_regions for one file's text per line of standard input
package main

import (
	"encoding/json"
	"fmt"
	"os"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: reader <request.json> | reader regions")
		os.Exit(2)
	}
	if os.Args[1] == "regions" {
		serveRegions()
		return
	}
	var request Request
	raw, err := os.ReadFile(os.Args[1])
	if err == nil {
		err = json.Unmarshal(raw, &request)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "the request could not be read:", err)
		os.Exit(1)
	}
	r := newReader(request.Root, request.Files)
	for _, module := range request.Modules {
		r.readModule(module)
	}
	r.finish()
	out, err := json.Marshal(r.facts)
	if err == nil {
		err = os.WriteFile(request.Out, out, 0o644)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "the facts could not be written:", err)
		os.Exit(1)
	}
}
