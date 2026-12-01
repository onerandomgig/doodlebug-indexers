import { PrismaClient } from "@prisma/client";

const prisma = new PrismaClient();

/** One user, by id. */
export async function GET(request: Request, { params }: { params: { id: string } }) {
  const user = await prisma.user.findUnique({ where: { id: params.id } });
  return Response.json(user);
}

export async function DELETE(request: Request, { params }: { params: { id: string } }) {
  await prisma.user.delete({ where: { id: params.id } });
  return new Response(null, { status: 204 });
}
