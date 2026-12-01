import { NextResponse, type NextRequest } from "next/server";

/** Sends anyone without a session to the sign-in page. */
export function middleware(request: NextRequest) {
  if (!request.cookies.get("session")) return NextResponse.redirect(new URL("/sign-in", request.url));
  return NextResponse.next();
}

export const config = { matcher: ["/todos/:path*"] };
