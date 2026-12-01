package cache

import (
	"context"
	"time"

	"github.com/redis/go-redis/v9"
)

// Cache keeps answers for a while in Redis.
type Cache struct {
	Client *redis.Client
}

func (c *Cache) Remember(ctx context.Context, key, value string) error {
	return c.Client.Set(ctx, key, value, time.Hour).Err()
}

func (c *Cache) Recall(ctx context.Context, key string) (string, error) {
	return c.Client.Get(ctx, key).Result()
}
