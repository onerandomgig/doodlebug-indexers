import express from "express";
import { DrizzleOrderStore, placeOrder } from "@shop/core";
import { renameCustomer, sweepCustomers } from "./customers";

const store = new DrizzleOrderStore();
const app = express();
const router = express.Router();

async function getOrder(req: express.Request, res: express.Response) {
  res.json(await store.list());
}

router.get("/:id", getOrder);
router.post("/", async (req, res) => {
  await placeOrder(store, req.body);
  res.sendStatus(201);
});
router.route("/:id/name").put(async (req, res) => {
  await renameCustomer(Number(req.params.id), req.body.name);
  res.sendStatus(204);
});

app.use("/orders", router);
setInterval(() => sweepCustomers(), 60_000);
app.listen(3000);
