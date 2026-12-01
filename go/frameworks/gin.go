package frameworks

// Gin: r := gin.Default(); v1 := r.Group("/api"); v1.GET("/users/:id", handler).
var Gin = &Router{
	Packages:  []string{"github.com/gin-gonic/gin"},
	Receivers: []string{"Engine", "RouterGroup", "IRoutes", "IRouter"},
	Create:    []string{"New", "Default"},
	Derive:    map[string]int{"Group": 0},
	Verbs: map[string]string{"GET": "GET", "POST": "POST", "PUT": "PUT", "PATCH": "PATCH", "DELETE": "DELETE",
		"HEAD": "HEAD", "OPTIONS": "OPTIONS", "Any": "ANY"},
	ByMethod: map[string]bool{"Handle": true},
	Params:   colonParams,
}
