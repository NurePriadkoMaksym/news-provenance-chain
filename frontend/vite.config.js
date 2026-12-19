import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// /api is proxied to the FastAPI backend (BACKEND_URL, default http://127.0.0.1:8000)
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": process.env.BACKEND_URL || "http://127.0.0.1:8000" } },
  preview: { port: 5173, proxy: { "/api": process.env.BACKEND_URL || "http://127.0.0.1:8000" } }
});
