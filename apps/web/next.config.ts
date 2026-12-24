import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Production runs from the self-contained .next/standalone bundle on the
  // VM (node server.js), so deploys copy artifacts instead of node_modules.
  output: "standalone",
  // The Assistant and Extract are gone: the agent does their work. Saved
  // links still lead somewhere.
  redirects: async () =>
    ["/assistant/:path*", "/extract/:path*"].map((source) => ({
      source,
      destination: "/dashboard",
      permanent: false,
    })),
  // Which pages may be shown inside ours: our own previews and the payment
  // window. A page the agent built runs in a frame, and this keeps it from
  // leading that frame anywhere else.
  headers: async () => [
    {
      source: "/:path*",
      headers: [
        {
          key: "Content-Security-Policy",
          value: "frame-src 'self' blob: data: https://*.razorpay.com",
        },
      ],
    },
  ],
};

export default nextConfig;
