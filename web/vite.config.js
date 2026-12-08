import { defineConfig } from "vite";

// Static PC Bridge site. Files in public/ are copied to the build output as-is.
export default defineConfig({
  base: "/",
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
