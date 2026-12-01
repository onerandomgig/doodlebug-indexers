import Koa from "koa";
import Router from "@koa/router";

const labels: string[] = [];

function listLabels(ctx: Koa.Context) {
  ctx.body = labels;
}

const api = new Router({ prefix: "/api" });
const labelRouter = new Router();

labelRouter.get("/", listLabels);
labelRouter.post("labels.add", "/:name", (ctx) => {
  labels.push(ctx.params.name);
  ctx.status = 201;
});
api.get("/health", (ctx) => {
  ctx.body = "ok";
});
api.use("/labels", labelRouter.routes());

const app = new Koa();
app.use(api.routes());
app.listen(3001);
