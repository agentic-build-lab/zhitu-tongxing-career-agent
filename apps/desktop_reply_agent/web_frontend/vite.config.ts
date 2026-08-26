import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const candidateBackendOrigin = "http://127.0.0.1:4328";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 4329,
    proxy: {
      "/api": {
        target: candidateBackendOrigin,
        changeOrigin: true,
        configure(proxy) {
          proxy.on("proxyReq", (proxyRequest) => {
            proxyRequest.setHeader("Origin", candidateBackendOrigin);
          });
        },
      },
    },
  },
});
