// Package catalog answers questions about the items for sale.
package catalog

import (
	"context"

	"example.com/shop/internal/store"
)

// ItemStore is where items are kept.
type ItemStore interface {
	GetItem(ctx context.Context, id int64) (store.Item, error)
}

// Service looks items up.
type Service struct {
	Items ItemStore
}

// Item finds one item by its id.
func (s *Service) Item(ctx context.Context, id int64) (store.Item, error) {
	return s.Items.GetItem(ctx, id)
}

// SQLItems keeps items in the database, through sqlc's queries.
type SQLItems struct {
	Queries *store.Queries
}

func (s SQLItems) GetItem(ctx context.Context, id int64) (store.Item, error) {
	return s.Queries.GetItem(ctx, id)
}
