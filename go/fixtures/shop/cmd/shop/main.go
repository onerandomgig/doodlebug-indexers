// Command shop runs the shop: four HTTP servers, a gRPC server, a sweeper and a nightly report.
package main

import (
	"context"
	"database/sql"
	"net"
	"net/http"

	"github.com/redis/go-redis/v9"
	"github.com/robfig/cron/v3"
	"google.golang.org/grpc"
	"gorm.io/gorm"

	"example.com/shop/internal/cache"
	"example.com/shop/internal/catalog"
	"example.com/shop/internal/jobs"
	"example.com/shop/internal/reports"
	"example.com/shop/internal/rpc"
	"example.com/shop/internal/store"
	"example.com/shop/internal/users"
	"example.com/shop/internal/web"
)

func main() {
	db, _ := sql.Open("postgres", "postgres://localhost/shop")
	queries := store.New(db)
	items := &catalog.Service{Items: catalog.SQLItems{Queries: queries}}
	people := &users.Repo{DB: &gorm.DB{}}
	remembered := &cache.Cache{Client: redis.NewClient(&redis.Options{Addr: "localhost:6379"})}

	go (&jobs.Sweeper{Queries: queries}).Run(context.Background())

	schedule := cron.New()
	schedule.AddFunc("@daily", (&reports.Reporter{Cache: remembered}).Nightly)
	schedule.Start()

	server := grpc.NewServer()
	rpc.RegisterShopServer(server, &rpc.Server{Catalog: items})
	listener, _ := net.Listen("tcp", ":9090")
	go server.Serve(listener)

	web.Health()
	go http.ListenAndServe(":8081", (&web.Items{Catalog: items}).Routes())
	go (&web.Users{Repo: people}).Engine().Run(":8082")
	go (&web.Admin{Cache: remembered}).Echo().Start(":8083")
	http.ListenAndServe(":8080", (&web.Orders{Repo: people}).Router())
}
