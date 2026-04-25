import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    // Allow access from Cloudflare Tunnel (random *.trycloudflare.com hosts)
    // and any LAN IP. ".trycloudflare.com" matches all subdomains.
    allowedHosts: [".trycloudflare.com", ".cfargotunnel.com", "localhost"],
    proxy: {
      "/api": "http://localhost:8080",
      "/ws": { target: "ws://localhost:8080", ws: true },
    },
  },
});
