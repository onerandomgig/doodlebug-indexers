package frameworks

import "strings"

// NetHTTP is the standard library's server: http.HandleFunc("/x", h), mux.Handle("/x", h) on an
// http.ServeMux, and Go 1.22 patterns that name the method and path parameters, "GET /items/{id}".
var NetHTTP = &Router{
	Packages:  []string{"net/http"},
	Receivers: []string{"ServeMux"},
	Create:    []string{"NewServeMux"},
	Verbs:     map[string]string{"Handle": "", "HandleFunc": ""},
	Default:   []string{"Handle", "HandleFunc"},
	Pattern:   pattern,
	Params:    braceParams,
}

// pattern splits "GET example.com/items/{id}" into its method and its path; the host is left out.
func pattern(written string) (method, path string) {
	written = strings.TrimSpace(written)
	if space := strings.IndexAny(written, " \t"); space > 0 {
		method, written = written[:space], strings.TrimSpace(written[space:])
	}
	if slash := strings.Index(written, "/"); slash > 0 {
		written = written[slash:]
	}
	return method, written
}
