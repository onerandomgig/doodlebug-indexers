package reports

import (
	"context"
	"net/http"
	"strings"

	"example.com/shop/internal/cache"
)

// Reporter sends the day's figures to the finance service.
type Reporter struct {
	Cache *cache.Cache
}

// Nightly posts the figures and remembers when it did.
func (r *Reporter) Nightly() {
	http.Post("https://finance.example.test/figures", "text/plain", strings.NewReader("figures"))
	r.Cache.Remember(context.Background(), "reported", "yes")
}
