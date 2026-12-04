/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // The hosted preview of this workspace reaches the dev server under *.e2b.app.
  allowedDevOrigins: ["*.e2b.app"],
  // With NEXT_PUBLIC_API_URL=/api the browser calls this server, which forwards
  // the request to the backend running on the same machine.
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: "http://127.0.0.1:8000/api/:path*",
      },
    ];
  },
};

export default nextConfig;
