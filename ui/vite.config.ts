import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// During `npm run dev`, API calls go to a server started with `reeldistill ui --port 8765 --no-browser`.
export default defineConfig({
  plugins: [react()],
  base: "./",
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 900 },
});
