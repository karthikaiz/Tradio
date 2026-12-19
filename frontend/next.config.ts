import type { NextConfig } from "next";

// The browser calls relative /api/*; Next forwards them to the backend.
const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"}/api/:path*` }];
  },
};

export default nextConfig;
