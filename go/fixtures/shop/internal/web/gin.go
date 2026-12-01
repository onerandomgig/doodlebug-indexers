package web

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"example.com/shop/internal/users"
)

// Users serves users with Gin.
type Users struct {
	Repo *users.Repo
}

// Engine makes the Gin engine with its groups.
func (h *Users) Engine() *gin.Engine {
	r := gin.Default()
	api := r.Group("/api")
	h.Register(api.Group("/users"))
	return r
}

// Register puts the user routes on whatever group it is given.
func (h *Users) Register(group *gin.RouterGroup) {
	group.GET("", h.list)
	group.GET("/", h.list)
	group.POST("/:id/name", func(c *gin.Context) {
		h.Repo.Rename(1, c.PostForm("name"))
		c.Status(http.StatusNoContent)
	})
}

// list answers every user.
func (h *Users) list(c *gin.Context) {
	found, _ := h.Repo.List()
	c.JSON(http.StatusOK, found)
}
