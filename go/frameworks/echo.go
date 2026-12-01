package frameworks

// Echo: e := echo.New(); g := e.Group("/admin"); g.GET("/users/:id", handler); e.Match([]string{"GET"}, ...).
var Echo = &Router{
	Packages:  []string{"github.com/labstack/echo"},
	Receivers: []string{"Echo", "Group"},
	Create:    []string{"New"},
	Derive:    map[string]int{"Group": 0},
	Verbs: map[string]string{"GET": "GET", "POST": "POST", "PUT": "PUT", "PATCH": "PATCH", "DELETE": "DELETE",
		"HEAD": "HEAD", "OPTIONS": "OPTIONS", "CONNECT": "CONNECT", "TRACE": "TRACE", "Any": "ANY"},
	ByMethod: map[string]bool{"Add": true},
	Methods:  map[string]bool{"Match": true},
	Params:   colonParams,
}
