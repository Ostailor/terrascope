import type { NextConfig } from "next";

const config: NextConfig = {
  turbopack: { root: process.cwd() },
  devIndicators: false,
  // Docker runs the standalone server. Local builds and Vercel use native Next.js.
  output: process.env.NEXT_STANDALONE === "1" ? "standalone" : undefined,
};

export default config;
