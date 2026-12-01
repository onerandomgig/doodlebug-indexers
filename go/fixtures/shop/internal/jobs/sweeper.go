package jobs

import (
	"context"
	"time"

	"example.com/shop/internal/store"
)

// Sweeper removes orders that expired.
type Sweeper struct {
	Queries *store.Queries
}

// Run sweeps every minute until the context ends.
func (s *Sweeper) Run(ctx context.Context) {
	ticker := time.NewTicker(time.Minute)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case now := <-ticker.C:
			s.Queries.DeleteExpiredOrders(ctx, now)
		}
	}
}
