package web

import (
	"encoding/json"
	"net/http"
	"strconv"

	"example.com/shop/internal/catalog"
)

// Items serves the catalog over the standard library's router.
type Items struct {
	Catalog *catalog.Service
}

// Routes puts the catalog's handlers on a new mux.
func (h *Items) Routes() *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /items/{id}", h.getItem)
	mux.Handle("/status", status{})
	return mux
}

// getItem answers one item, by id.
func (h *Items) getItem(w http.ResponseWriter, r *http.Request) {
	id, _ := strconv.ParseInt(r.PathValue("id"), 10, 64)
	item, err := h.Catalog.Item(r.Context(), id)
	if err != nil {
		http.Error(w, err.Error(), http.StatusNotFound)
		return
	}
	json.NewEncoder(w).Encode(item)
}

type status struct{}

func (status) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Write([]byte("ok"))
}

// Health is registered on the default mux.
func Health() {
	http.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	})
}
