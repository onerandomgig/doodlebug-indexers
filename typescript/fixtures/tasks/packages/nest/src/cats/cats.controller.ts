import { Body, Controller, Delete, Get, Param, Post, Version } from "@nestjs/common";
import { CatsService } from "./cats.service";

@Controller("cats")
export class CatsController {
  constructor(private readonly cats: CatsService) {}

  /** List the cats. */
  @Get()
  findAll() {
    return this.cats.findAll();
  }

  @Get(":id/kittens")
  kittens(@Param("id") id: string) {
    return [];
  }

  @Post()
  create(@Body() body: { name: string }) {
    return this.cats.create(body.name);
  }

  @Version("2")
  @Delete(":id")
  remove(@Param("id") id: string) {
    return this.cats.remove(Number(id));
  }
}
