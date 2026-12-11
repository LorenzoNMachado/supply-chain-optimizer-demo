import {fileURLToPath} from "node:url";
import {defineConfig} from "vite";
import react from "@vitejs/plugin-react";

const local = (path: string) => fileURLToPath(new URL(path, import.meta.url));
export default defineConfig({
  base: "./",
  publicDir: local("../runs/frontend/evidence"),
  plugins: [react()],
  resolve: {alias: [{find: /^\.\/strategy\/model\.js$/, replacement: local("../dashboard/model.js")}]},
});
