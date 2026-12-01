package frameworks

// Chi: r := chi.NewRouter(); r.Get("/{id}", h); r.Route("/articles", func(r chi.Router) { ... });
// r.Mount("/admin", adminRouter()); r.With(middleware).Get(...).
var Chi = &Router{
	Packages:  []string{"github.com/go-chi/chi"},
	Receivers: []string{"Mux", "Router"},
	Create:    []string{"NewRouter", "NewMux"},
	Derive:    map[string]int{"With": -1},
	Verbs: map[string]string{"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE",
		"Head": "HEAD", "Options": "OPTIONS", "Connect": "CONNECT", "Trace": "TRACE", "Handle": "ANY", "HandleFunc": "ANY"},
	ByMethod: map[string]bool{"Method": true, "MethodFunc": true},
	Nest:     map[string]int{"Route": 0, "Group": -1},
	Mount:    map[string]bool{"Mount": true},
	Params:   braceParams,
}
