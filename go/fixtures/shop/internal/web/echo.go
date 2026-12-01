package web

import (
	"net/http"

	"github.com/labstack/echo/v4"

	"example.com/shop/internal/cache"
)

// Admin serves the admin pages with Echo.
type Admin struct {
	Cache *cache.Cache
}

func (h *Admin) Echo() *echo.Echo {
	e := echo.New()
	admin := e.Group("/admin")
	admin.GET("/stats/:name", h.stats)
	e.Match([]string{"PUT", "PATCH"}, "/admin/notes", h.note)
	return e
}

// stats answers a remembered figure.
func (h *Admin) stats(c echo.Context) error {
	value, _ := h.Cache.Recall(c.Request().Context(), "stats:"+c.Param("name"))
	return c.String(http.StatusOK, value)
}

func (h *Admin) note(c echo.Context) error {
	return h.Cache.Remember(c.Request().Context(), "note", c.FormValue("text"))
}
