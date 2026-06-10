import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Served by FastAPI at /app (StaticFiles). API calls use absolute paths ("/query", "/documents/..")
// so they hit the backend root regardless of base. Dev server proxies them to :8000.
export default defineConfig({
  base: "/app/",
  plugins: [react()],
  server: {
    proxy: {
      "/query": "http://localhost:8000",
      "/documents": "http://localhost:8000",
      "/jobs": "http://localhost:8000",
      "/graph": "http://localhost:8000",
      "/health": "http://localhost:8000",
      "/readiness": "http://localhost:8000",
    },
  },
});
