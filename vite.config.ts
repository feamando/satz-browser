import path from "node:path";
import { defineConfig } from "vite";

const host = process.env.TAURI_DEV_HOST;

export default defineConfig(async () => ({
  clearScreen: false,
  resolve: {
    alias: {
      entities: path.resolve(import.meta.dirname, "src/notes_editor/shims/entities.ts"),
      "linkify-it": path.resolve(import.meta.dirname, "src/notes_editor/shims/linkify_it.ts"),
      linkifyjs: path.resolve(import.meta.dirname, "src/notes_editor/shims/linkifyjs.ts"),
    },
  },
  server: {
    port: 1420,
    strictPort: true,
    host: host || false,
    hmr: host
      ? {
          protocol: "ws",
          host,
          port: 1421,
        }
      : undefined,
    watch: {
      ignored: ["**/src-tauri/**"],
    },
  },
}));
