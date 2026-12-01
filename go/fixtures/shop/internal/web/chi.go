package web

import (
	"net/http"

	"github.com/go-chi/chi/v5"

	"example.com/shop/internal/users"
)

// Orders serves orders with chi.
type Orders struct {
	Repo *users.Repo
}

func (h *Orders) Router() chi.Router {
	r := chi.NewRouter()
	r.Route("/orders", func(r chi.Router) {
		r.Get("/{id:[0-9]+}", h.getOrder)
	})
	r.Mount("/v2", h.v2())
	return r
}

func (h *Orders) v2() http.Handler {
	r := chi.NewRouter()
	r.Post("/users", h.createUser)
	return r
}

func (h *Orders) getOrder(w http.ResponseWriter, r *http.Request) {
	w.Write([]byte(chi.URLParam(r, "id")))
}

func (h *Orders) createUser(w http.ResponseWriter, r *http.Request) {
	h.Repo.Create(&users.User{Email: r.FormValue("email")})
}
