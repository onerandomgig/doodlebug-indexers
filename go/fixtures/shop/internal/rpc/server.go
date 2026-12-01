package rpc

import (
	"context"

	"example.com/shop/internal/catalog"
)

// Server is the gRPC service. Ping is left to the generated stub.
type Server struct {
	UnimplementedShopServer
	Catalog *catalog.Service
}

// GetItem answers one item's name.
func (s *Server) GetItem(ctx context.Context, in *GetItemRequest) (*ItemReply, error) {
	item, err := s.Catalog.Item(ctx, in.Id)
	return &ItemReply{Name: item.Name}, err
}
